package com.stellar.consistency;

import com.stellar.entity.ConsistencyTask;
import com.stellar.entity.MallOrder;
import com.stellar.mapper.ConsistencyTaskMapper;
import com.stellar.mapper.MallOrderMapper;
import com.stellar.service.PointsService;
import com.stellar.service.SalesFacade;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashMap;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
@DisplayName("ConsistencyTaskProcessor — 补偿任务分发、退避与死信")
class ConsistencyTaskProcessorTest {

    @Mock private ConsistencyTaskMapper taskMapper;
    @Mock private PointsService pointsService;
    @Mock private SalesFacade salesFacade;
    @Mock private MallOrderMapper mallOrderMapper;

    @InjectMocks
    private ConsistencyTaskProcessor processor;

    private ConsistencyTask task(long id, String type, String payload) {
        return task(id, type, payload, 0, 5);
    }

    private ConsistencyTask task(long id, String type, String payload, int retryCount, int maxAttempt) {
        return ConsistencyTask.builder()
                .id(id)
                .taskType(type)
                .bizKey(type + ":" + id)
                .bizId("biz-" + id)
                .payloadJson(payload)
                .status(ConsistencyTask.STATUS_PENDING)
                .retryCount(retryCount)
                .maxAttempt(maxAttempt)
                .build();
    }

    private void stubClaimsAndLoads(Map<Long, ConsistencyTask> tasks) {
        when(taskMapper.claim(anyLong(), any(LocalDateTime.class))).thenReturn(1);
        when(taskMapper.getById(anyLong())).thenAnswer(inv -> tasks.get((Long) inv.getArgument(0)));
    }

    @Test
    @DisplayName("七种任务类型按 payload 正确分发并标记成功")
    void processOne_routesAllTaskTypes() {
        Map<Long, ConsistencyTask> tasks = new HashMap<>();
        tasks.put(1L, task(1L, "POINTS_EARN", "{\"userId\":\"7\",\"orderId\":\"100\",\"payAmount\":\"88.50\"}"));
        tasks.put(2L, task(2L, "POINTS_CONSUME", "{\"userId\":\"7\",\"orderId\":\"100\"}"));
        tasks.put(3L, task(3L, "POINTS_UNFREEZE", "{\"userId\":\"8\",\"orderId\":\"101\"}"));
        tasks.put(4L, task(4L, "POINTS_RECLAIM", "{\"userId\":\"9\",\"orderId\":\"102\"}"));
        tasks.put(5L, task(5L, "POINTS_REFUND",
                "{\"userId\":\"10\",\"orderId\":\"103\",\"refundKey\":\"55\",\"refundAmount\":\"5.00\"}"));
        tasks.put(6L, task(6L, "SALES_INCR", "{\"orderId\":\"104\"}"));
        tasks.put(7L, task(7L, "SALES_DECR", "{\"orderId\":\"105\",\"skuId\":\"66\"}"));
        stubClaimsAndLoads(tasks);

        MallOrder order = MallOrder.builder()
                .id(103L).payAmount(new BigDecimal("9.00"))
                .pointsDeducted(100).pointsAmount(BigDecimal.ONE)
                .build();
        when(mallOrderMapper.getById(103L)).thenReturn(order);

        for (long id = 1; id <= 7; id++) {
            assertTrue(processor.processOne(id), "任务 " + id + " 应执行成功");
        }

        verify(pointsService).earnByOrder(7L, 100L, new BigDecimal("88.50"));
        verify(pointsService).consumeFrozenPointsForOrder(7L, 100L);
        verify(pointsService).unfreezePointsForOrder(8L, 101L);
        verify(pointsService).reclaimOrderEarnPoints(9L, 102L);
        verify(pointsService).refundPointsForOrder(10L, 103L, new BigDecimal("0.5556"), "55");
        verify(salesFacade).applyIncrement(104L);
        verify(salesFacade).applyDecrement(105L, 66L);
        verify(taskMapper, times(7)).markSuccess(anyLong(), eq(1), any(LocalDateTime.class));
        verify(taskMapper, never()).markFailed(anyLong(), anyInt(), anyInt(), any(), any(), any());
    }

    @Test
    @DisplayName("退款任务优先使用 payload 中的比例，空 refundKey 回退为 ORDER")
    void processOne_refundUsesPayloadRatioAndDefaultKey() {
        ConsistencyTask t = task(5L, "POINTS_REFUND",
                "{\"userId\":\"10\",\"orderId\":\"103\",\"refundKey\":\" \",\"refundRatio\":\"0.5000\"}");
        stubClaimsAndLoads(Collections.singletonMap(5L, t));

        assertTrue(processor.processOne(5L));

        verify(pointsService).refundPointsForOrder(10L, 103L, new BigDecimal("0.5000"), "ORDER");
        verify(mallOrderMapper, never()).getById(anyLong());
        verify(taskMapper).markSuccess(eq(5L), eq(1), any(LocalDateTime.class));
    }

    @Test
    @DisplayName("退款任务无比例且订单无需退积分 → 直接成功跳过")
    void processOne_refundWithoutRatioAndNoPointsDeducted_isNoopSuccess() {
        ConsistencyTask t = task(5L, "POINTS_REFUND",
                "{\"userId\":\"10\",\"orderId\":\"103\",\"refundKey\":\"55\",\"refundAmount\":\"5.00\"}");
        stubClaimsAndLoads(Collections.singletonMap(5L, t));
        when(mallOrderMapper.getById(103L)).thenReturn(
                MallOrder.builder().id(103L).payAmount(BigDecimal.TEN).pointsDeducted(0).build());

        assertTrue(processor.processOne(5L));

        verify(pointsService, never()).refundPointsForOrder(anyLong(), anyLong(), any(), anyString());
        verify(taskMapper).markSuccess(eq(5L), eq(1), any(LocalDateTime.class));
        verify(taskMapper, never()).markFailed(anyLong(), anyInt(), anyInt(), any(), any(), any());
    }

    @Test
    @DisplayName("首次失败 → 保持待处理，30 秒后退避重试")
    void processOne_failure_schedules30sBackoff() {
        ConsistencyTask t = task(2L, "POINTS_CONSUME", "{\"userId\":\"7\",\"orderId\":\"100\"}");
        stubClaimsAndLoads(Collections.singletonMap(2L, t));
        doThrow(new RuntimeException("boom")).when(pointsService).consumeFrozenPointsForOrder(7L, 100L);

        assertFalse(processor.processOne(2L));

        ArgumentCaptor<LocalDateTime> nextCap = ArgumentCaptor.forClass(LocalDateTime.class);
        ArgumentCaptor<LocalDateTime> nowCap = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(taskMapper).markFailed(eq(2L), eq(ConsistencyTask.STATUS_PENDING), eq(1),
                nextCap.capture(), nowCap.capture(), eq("boom"));
        assertEquals(nowCap.getValue().plusSeconds(30), nextCap.getValue());
        verify(taskMapper, never()).markSuccess(anyLong(), anyInt(), any());
    }

    @Test
    @DisplayName("第三次失败 → 指数退避 120 秒；无消息异常回退为类名")
    void processOne_thirdFailure_schedules120sBackoffAndUsesExceptionName() {
        ConsistencyTask t = task(4L, "POINTS_RECLAIM", "{\"userId\":\"9\",\"orderId\":\"102\"}", 2, 5);
        stubClaimsAndLoads(Collections.singletonMap(4L, t));
        when(pointsService.reclaimOrderEarnPoints(9L, 102L)).thenThrow(new RuntimeException());

        assertFalse(processor.processOne(4L));

        ArgumentCaptor<LocalDateTime> nextCap = ArgumentCaptor.forClass(LocalDateTime.class);
        ArgumentCaptor<LocalDateTime> nowCap = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(taskMapper).markFailed(eq(4L), eq(ConsistencyTask.STATUS_PENDING), eq(3),
                nextCap.capture(), nowCap.capture(), eq("RuntimeException"));
        assertEquals(nowCap.getValue().plusSeconds(120), nextCap.getValue());
    }

    @Test
    @DisplayName("达到最大尝试次数 → 转 DEAD 并截断超长错误信息")
    void processOne_deadAtMaxAttempt_truncatesError() {
        ConsistencyTask t = task(1L, "POINTS_EARN",
                "{\"userId\":\"7\",\"orderId\":\"100\",\"payAmount\":\"1.00\"}", 4, 5);
        stubClaimsAndLoads(Collections.singletonMap(1L, t));
        String longMsg = "x".repeat(1500);
        org.mockito.Mockito.doThrow(new IllegalStateException(longMsg))
                .when(pointsService).earnByOrder(7L, 100L, new BigDecimal("1.00"));

        assertFalse(processor.processOne(1L));

        ArgumentCaptor<String> errCap = ArgumentCaptor.forClass(String.class);
        ArgumentCaptor<LocalDateTime> nextCap = ArgumentCaptor.forClass(LocalDateTime.class);
        ArgumentCaptor<LocalDateTime> nowCap = ArgumentCaptor.forClass(LocalDateTime.class);
        verify(taskMapper).markFailed(eq(1L), eq(ConsistencyTask.STATUS_DEAD), eq(5),
                nextCap.capture(), nowCap.capture(), errCap.capture());
        assertEquals(1000, errCap.getValue().length());
        assertEquals(longMsg.substring(0, 1000), errCap.getValue());
        assertEquals(nowCap.getValue(), nextCap.getValue());
    }

    @Test
    @DisplayName("CAS 抢占失败 → 返回 false，不执行任务")
    void processOne_claimReturnsZero_skips() {
        when(taskMapper.claim(eq(1L), any(LocalDateTime.class))).thenReturn(0);

        assertFalse(processor.processOne(1L));

        verify(taskMapper, never()).getById(anyLong());
        verifyNoInteractions(pointsService, salesFacade, mallOrderMapper);
        verify(taskMapper, never()).markSuccess(anyLong(), anyInt(), any());
        verify(taskMapper, never()).markFailed(anyLong(), anyInt(), anyInt(), any(), any(), any());
    }

    @Test
    @DisplayName("payload 缺字段 → 标记失败且不调用下游服务")
    void processOne_missingPayloadField_marksFailed() {
        ConsistencyTask t = task(1L, "POINTS_EARN", "{}");
        stubClaimsAndLoads(Collections.singletonMap(1L, t));

        assertFalse(processor.processOne(1L));

        verifyNoInteractions(pointsService, salesFacade, mallOrderMapper);
        ArgumentCaptor<String> errCap = ArgumentCaptor.forClass(String.class);
        verify(taskMapper).markFailed(eq(1L), eq(ConsistencyTask.STATUS_PENDING), eq(1),
                any(LocalDateTime.class), any(LocalDateTime.class), errCap.capture());
        assertTrue(errCap.getValue().contains("缺少字段: userId"), "实际: " + errCap.getValue());
    }

    @Test
    @DisplayName("payload JSON 非法 → 标记失败")
    void processOne_malformedPayload_marksFailed() {
        ConsistencyTask t = task(6L, "SALES_INCR", "{not-json");
        stubClaimsAndLoads(Collections.singletonMap(6L, t));

        assertFalse(processor.processOne(6L));

        verifyNoInteractions(pointsService, salesFacade, mallOrderMapper);
        verify(taskMapper).markFailed(eq(6L), eq(ConsistencyTask.STATUS_PENDING), eq(1),
                any(LocalDateTime.class), any(LocalDateTime.class), contains("payload 解析失败"));
    }

    @Test
    @DisplayName("手动重试：任务正在处理中或不存在 → 返回 false，不抢占")
    void retryTask_whenResetReturnsZero_returnsFalse() {
        when(taskMapper.resetForRetry(eq(9L), any(LocalDateTime.class))).thenReturn(0);

        assertFalse(processor.retryTask(9L));

        verify(taskMapper, never()).claim(anyLong(), any());
        verifyNoInteractions(pointsService, salesFacade, mallOrderMapper);
    }

    @Test
    @DisplayName("手动重试：重置成功 → 立即抢占执行")
    void retryTask_whenResetSucceeds_processesTask() {
        ConsistencyTask t = task(6L, "SALES_INCR", "{\"orderId\":\"104\"}");
        when(taskMapper.resetForRetry(eq(6L), any(LocalDateTime.class))).thenReturn(1);
        stubClaimsAndLoads(Collections.singletonMap(6L, t));

        assertTrue(processor.retryTask(6L));

        verify(salesFacade).applyIncrement(104L);
        verify(taskMapper).markSuccess(eq(6L), eq(1), any(LocalDateTime.class));
    }

    @Test
    @DisplayName("手动重试 id 为空 → 直接返回 false")
    void retryTask_nullId_returnsFalse() {
        assertFalse(processor.retryTask(null));
        verifyNoInteractions(taskMapper, pointsService, salesFacade, mallOrderMapper);
    }

    @Test
    @DisplayName("批量处理：先回收超时租约，再逐个抢占到期任务")
    void processDue_resetsStaleAndProcessesClaimedTasks() {
        when(taskMapper.resetStaleProcessing(any(LocalDateTime.class), any(LocalDateTime.class))).thenReturn(1);
        when(taskMapper.listDue(any(LocalDateTime.class), eq(10)))
                .thenReturn(Arrays.asList(task(6L, "SALES_INCR", "{\"orderId\":\"104\"}"),
                        task(7L, "SALES_INCR", "{\"orderId\":\"105\"}")));
        when(taskMapper.claim(eq(6L), any(LocalDateTime.class))).thenReturn(1);
        when(taskMapper.claim(eq(7L), any(LocalDateTime.class))).thenReturn(0);
        when(taskMapper.getById(6L)).thenReturn(task(6L, "SALES_INCR", "{\"orderId\":\"104\"}"));

        assertEquals(1, processor.processDue(10));

        verify(taskMapper).resetStaleProcessing(any(LocalDateTime.class), any(LocalDateTime.class));
        verify(salesFacade).applyIncrement(104L);
        verify(taskMapper).markSuccess(eq(6L), eq(1), any(LocalDateTime.class));
        verify(taskMapper, never()).getById(7L);
    }

    @Test
    @DisplayName("批量处理：超时回收异常不影响本轮查询，空列表返回 0")
    void processDue_resetThrows_stillQueriesAndReturnsZero() {
        when(taskMapper.resetStaleProcessing(any(LocalDateTime.class), any(LocalDateTime.class)))
                .thenThrow(new RuntimeException("db busy"));
        when(taskMapper.listDue(any(LocalDateTime.class), anyInt())).thenReturn(Collections.emptyList());

        assertEquals(0, processor.processDue(0));

        verify(taskMapper).listDue(any(LocalDateTime.class), eq(50));
        verify(taskMapper, never()).claim(anyLong(), any());
    }

    @Test
    @DisplayName("批量处理：查询到期任务异常 → 返回 0 不抛出")
    void processDue_listDueThrows_returnsZero() {
        when(taskMapper.listDue(any(LocalDateTime.class), anyInt())).thenThrow(new RuntimeException("db down"));

        assertEquals(0, processor.processDue(5));
    }
}
