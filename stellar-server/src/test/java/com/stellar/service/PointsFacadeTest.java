package com.stellar.service;

import com.stellar.consistency.ConsistencyTaskType;
import com.stellar.entity.MallOrder;
import com.stellar.mapper.MallOrderMapper;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.math.BigDecimal;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
@DisplayName("PointsFacade — 积分副作用降级、补偿入队与退款比例")
class PointsFacadeTest {

    @Mock private PointsService pointsService;
    @Mock private MallOrderMapper mallOrderMapper;
    @Mock private ConsistencyTaskService consistencyTaskService;

    @InjectMocks
    private PointsFacade pointsFacade;

    private MallOrder order() {
        return MallOrder.builder()
                .id(100L)
                .payAmount(new BigDecimal("9.00"))
                .pointsAmount(BigDecimal.ONE)
                .pointsDeducted(100)
                .build();
    }

    @Test
    @DisplayName("发放奖励积分成功 → 不入队补偿")
    void earnForOrderQuietly_success_noEnqueue() {
        pointsFacade.earnForOrderQuietly(7L, 100L, new BigDecimal("88.50"));

        verify(pointsService).earnByOrder(7L, 100L, new BigDecimal("88.50"));
        verifyNoInteractions(consistencyTaskService, mallOrderMapper);
    }

    @Test
    @DisplayName("发放奖励积分失败 → 入队 POINTS_EARN 并保留金额")
    void earnForOrderQuietly_failure_enqueuesWithPayAmount() {
        doThrow(new RuntimeException("points down"))
                .when(pointsService).earnByOrder(7L, 100L, new BigDecimal("88.50"));

        pointsFacade.earnForOrderQuietly(7L, 100L, new BigDecimal("88.50"));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_EARN),
                eq("POINTS_EARN:100"), eq("100"), payloadCap.capture());
        assertEquals("7", payloadCap.getValue().get("userId"));
        assertEquals("100", payloadCap.getValue().get("orderId"));
        assertEquals("88.50", payloadCap.getValue().get("payAmount"));
    }

    @Test
    @DisplayName("消费冻结积分失败 → 入队 POINTS_CONSUME")
    void consumeFrozenForOrderQuietly_failure_enqueues() {
        doThrow(new RuntimeException("points down")).when(pointsService).consumeFrozenPointsForOrder(7L, 100L);

        pointsFacade.consumeFrozenForOrderQuietly(7L, 100L);

        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_CONSUME),
                eq("POINTS_CONSUME:100"), eq("100"), anyMap());
    }

    @Test
    @DisplayName("取消订单解冻失败 → 入队 POINTS_UNFREEZE")
    void unfreezeForOrderQuietly_failure_enqueues() {
        doThrow(new RuntimeException("points down")).when(pointsService).unfreezePointsForOrder(7L, 100L);

        pointsFacade.unfreezeForOrderQuietly(7L, 100L);

        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_UNFREEZE),
                eq("POINTS_UNFREEZE:100"), eq("100"), anyMap());
        verify(consistencyTaskService, never()).enqueueInNewTransaction(any(), any(), any(), any());
    }

    @Test
    @DisplayName("下单回滚解冻失败 → 走 REQUIRES_NEW 入队，避免随回滚丢失")
    void unfreezeAfterRollbackQuietly_failure_usesNewTransaction() {
        doThrow(new RuntimeException("points down")).when(pointsService).unfreezePointsForOrder(7L, 100L);

        pointsFacade.unfreezeAfterRollbackQuietly(7L, 100L);

        verify(consistencyTaskService).enqueueInNewTransaction(eq(ConsistencyTaskType.POINTS_UNFREEZE),
                eq("POINTS_UNFREEZE:100"), eq("100"), anyMap());
        verify(consistencyTaskService, never()).enqueue(any(), any(), any(), any());
    }

    @Test
    @DisplayName("退款收回奖励积分失败 → 入队 POINTS_RECLAIM")
    void reclaimEarnForOrderQuietly_failure_enqueues() {
        when(pointsService.reclaimOrderEarnPoints(7L, 100L)).thenThrow(new RuntimeException("points down"));

        pointsFacade.reclaimEarnForOrderQuietly(7L, 100L);

        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_RECLAIM),
                eq("POINTS_RECLAIM:100"), eq("100"), anyMap());
    }

    @Test
    @DisplayName("退款退还抵扣积分成功 → 按实付金额算比例，不入队")
    void refundForOrderQuietly_success_noEnqueue() {
        when(mallOrderMapper.getById(100L)).thenReturn(order());

        pointsFacade.refundForOrderQuietly(7L, 100L, new BigDecimal("5.00"), "55");

        verify(pointsService).refundPointsForOrder(7L, 100L, new BigDecimal("0.5556"), "55");
        verifyNoInteractions(consistencyTaskService);
    }

    @Test
    @DisplayName("退款退还抵扣积分失败 → 入队 POINTS_REFUND（售后单维度 key + 比例）")
    void refundForOrderQuietly_failure_enqueuesKeyedTaskWithRatio() {
        when(mallOrderMapper.getById(100L)).thenReturn(order());
        when(pointsService.refundPointsForOrder(7L, 100L, new BigDecimal("0.5556"), "55"))
                .thenThrow(new RuntimeException("points down"));

        pointsFacade.refundForOrderQuietly(7L, 100L, new BigDecimal("5.00"), "55");

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_REFUND),
                eq("POINTS_REFUND:100:55"), eq("100"), payloadCap.capture());
        Map<String, Object> payload = payloadCap.getValue();
        assertEquals("7", payload.get("userId"));
        assertEquals("100", payload.get("orderId"));
        assertEquals("5.00", payload.get("refundAmount"));
        assertEquals("55", payload.get("refundKey"));
        assertEquals("0.5556", payload.get("refundRatio"));
    }

    @Test
    @DisplayName("退款 refundKey 为空白 → 回退为 ORDER")
    void refundForOrderQuietly_blankRefundKey_defaultsToOrder() {
        when(mallOrderMapper.getById(100L)).thenReturn(order());
        when(pointsService.refundPointsForOrder(eq(7L), eq(100L), any(), eq("ORDER")))
                .thenThrow(new RuntimeException("points down"));

        pointsFacade.refundForOrderQuietly(7L, 100L, new BigDecimal("5.00"), "  ");

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_REFUND),
                eq("POINTS_REFUND:100:ORDER"), eq("100"), payloadCap.capture());
        assertEquals("ORDER", payloadCap.getValue().get("refundKey"));
    }

    @Test
    @DisplayName("订单不存在或未使用积分抵扣 → 直接跳过，不调积分服务也不入队")
    void refundForOrderQuietly_orderMissingOrNoPointsDeducted_noop() {
        when(mallOrderMapper.getById(100L)).thenReturn(null);
        pointsFacade.refundForOrderQuietly(7L, 100L, BigDecimal.ONE, "55");

        when(mallOrderMapper.getById(101L)).thenReturn(
                MallOrder.builder().id(101L).payAmount(BigDecimal.TEN).pointsDeducted(0).build());
        pointsFacade.refundForOrderQuietly(7L, 101L, BigDecimal.ONE, "56");

        verifyNoInteractions(pointsService, consistencyTaskService);
    }

    @Test
    @DisplayName("退款查订单异常 → 仍入队且 payload 不带比例，由处理器重算")
    void refundForOrderQuietly_loadOrderThrows_enqueuesWithoutRatio() {
        when(mallOrderMapper.getById(100L)).thenThrow(new RuntimeException("db down"));

        pointsFacade.refundForOrderQuietly(7L, 100L, new BigDecimal("5.00"), "55");

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.POINTS_REFUND),
                eq("POINTS_REFUND:100:55"), eq("100"), payloadCap.capture());
        Map<String, Object> payload = payloadCap.getValue();
        assertEquals("5.00", payload.get("refundAmount"));
        assertEquals("55", payload.get("refundKey"));
        assertFalse(payload.containsKey("refundRatio"));
        verifyNoInteractions(pointsService);
    }

    @Test
    @DisplayName("补偿入队本身失败 → 吞掉异常，不阻断退款主流程")
    void refundForOrderQuietly_enqueueFailure_swallowed() {
        when(mallOrderMapper.getById(100L)).thenReturn(order());
        when(pointsService.refundPointsForOrder(eq(7L), eq(100L), any(), eq("55")))
                .thenThrow(new RuntimeException("points down"));
        doThrow(new RuntimeException("db down"))
                .when(consistencyTaskService).enqueue(any(), any(), any(), any());

        assertDoesNotThrow(() ->
                pointsFacade.refundForOrderQuietly(7L, 100L, new BigDecimal("5.00"), "55"));
    }

    @Test
    @DisplayName("退款比例：订单为空/未抵扣/分母非法 → null")
    void calculateRefundRatio_invalidCases_returnNull() {
        assertNull(PointsFacade.calculateRefundRatio(null, BigDecimal.ONE));
        assertNull(PointsFacade.calculateRefundRatio(
                MallOrder.builder().payAmount(BigDecimal.TEN).build(), BigDecimal.ONE));
        assertNull(PointsFacade.calculateRefundRatio(
                MallOrder.builder().payAmount(BigDecimal.TEN).pointsDeducted(0).build(), BigDecimal.ONE));
        assertNull(PointsFacade.calculateRefundRatio(
                MallOrder.builder().payAmount(BigDecimal.ZERO).pointsAmount(BigDecimal.ZERO)
                        .pointsDeducted(100).build(), BigDecimal.ONE));
    }

    @Test
    @DisplayName("退款比例：优先实付金额为分母，实付为 0 时回退实付+积分抵扣金额")
    void calculateRefundRatio_usesPayAmountThenFallback() {
        MallOrder payOrder = MallOrder.builder()
                .payAmount(new BigDecimal("9.00")).pointsAmount(BigDecimal.ONE).pointsDeducted(100).build();
        assertEquals(new BigDecimal("0.3333"),
                PointsFacade.calculateRefundRatio(payOrder, new BigDecimal("3.00")));

        MallOrder pointsOnlyOrder = MallOrder.builder()
                .payAmount(BigDecimal.ZERO).pointsAmount(BigDecimal.TEN).pointsDeducted(1000).build();
        assertEquals(new BigDecimal("0.5000"),
                PointsFacade.calculateRefundRatio(pointsOnlyOrder, new BigDecimal("5.00")));
    }

    @Test
    @DisplayName("退款比例：金额超过分母时封顶为 1，退款金额为空时比例为 0")
    void calculateRefundRatio_capsAtOneAndHandlesNullAmount() {
        MallOrder payOrder = MallOrder.builder()
                .payAmount(new BigDecimal("9.00")).pointsDeducted(100).build();
        assertEquals(BigDecimal.ONE, PointsFacade.calculateRefundRatio(payOrder, new BigDecimal("20.00")));

        BigDecimal ratio = PointsFacade.calculateRefundRatio(payOrder, null);
        assertNotNull(ratio);
        assertEquals(0, ratio.compareTo(BigDecimal.ZERO));
    }
}
