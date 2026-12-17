package com.stellar.service;

import com.stellar.consistency.ConsistencyTaskType;
import com.stellar.entity.MallOrderItem;
import com.stellar.mapper.MallOrderItemMapper;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.math.BigDecimal;
import java.util.Arrays;
import java.util.Collections;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
@DisplayName("SalesFacade — 销量副作用降级与补偿入队")
class SalesFacadeTest {

    @Mock private SalesCountService salesCountService;
    @Mock private MallOrderItemMapper mallOrderItemMapper;
    @Mock private ConsistencyTaskService consistencyTaskService;

    @InjectMocks
    private SalesFacade salesFacade;

    private MallOrderItem item(long id, long skuId, long spuId, int qty) {
        return MallOrderItem.builder()
                .id(id).orderId(100L).skuId(skuId).spuId(spuId)
                .spuName("商品").skuSpecs("默认")
                .price(BigDecimal.TEN).qty(qty).subtotal(BigDecimal.TEN)
                .build();
    }

    @Test
    @DisplayName("支付后累加销量成功 → 逐条应用，不入队补偿")
    void incrementForOrderQuietly_success_appliesAllItems() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Arrays.asList(item(1L, 55L, 3L, 2), item(2L, 66L, 4L, 1)));

        salesFacade.incrementForOrderQuietly(100L);

        verify(salesCountService).applyIncrement(100L, 1L, 3L, 2);
        verify(salesCountService).applyIncrement(100L, 2L, 4L, 1);
        verifyNoInteractions(consistencyTaskService);
    }

    @Test
    @DisplayName("累加部分条目失败 → 继续处理后序条目并抛出汇总异常")
    void applyIncrement_partialFailure_continuesAndThrows() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Arrays.asList(item(1L, 55L, 3L, 2), item(2L, 66L, 4L, 1)));
        when(salesCountService.applyIncrement(100L, 1L, 3L, 2))
                .thenThrow(new RuntimeException("spu missing"));
        when(salesCountService.applyIncrement(100L, 2L, 4L, 1)).thenReturn(true);

        IllegalStateException ex = assertThrows(IllegalStateException.class,
                () -> salesFacade.applyIncrement(100L));

        assertTrue(ex.getMessage().contains("100"), "实际: " + ex.getMessage());
        verify(salesCountService).applyIncrement(100L, 1L, 3L, 2);
        verify(salesCountService).applyIncrement(100L, 2L, 4L, 1);
    }

    @Test
    @DisplayName("累加失败 → 入队 SALES_INCR，payload 带 orderId")
    void incrementForOrderQuietly_failure_enqueuesSalesIncr() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Collections.singletonList(item(1L, 55L, 3L, 2)));
        when(salesCountService.applyIncrement(100L, 1L, 3L, 2))
                .thenThrow(new RuntimeException("spu missing"));

        assertDoesNotThrow(() -> salesFacade.incrementForOrderQuietly(100L));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.SALES_INCR),
                eq("SALES_INCR:100"), eq("100"), payloadCap.capture());
        assertEquals("100", payloadCap.getValue().get("orderId"));
    }

    @Test
    @DisplayName("累加入队失败 → 吞掉异常不阻断支付主流程")
    void incrementForOrderQuietly_enqueueFailure_swallowed() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Collections.singletonList(item(1L, 55L, 3L, 2)));
        when(salesCountService.applyIncrement(100L, 1L, 3L, 2))
                .thenThrow(new RuntimeException("spu missing"));
        doThrow(new RuntimeException("db down")).when(consistencyTaskService).enqueue(any(), any(), any(), any());

        assertDoesNotThrow(() -> salesFacade.incrementForOrderQuietly(100L));
    }

    @Test
    @DisplayName("退款回减销量 → 只处理匹配 SKU 的条目")
    void decrementForRefundQuietly_success_onlyMatchingSku() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Arrays.asList(item(1L, 55L, 3L, 2), item(2L, 66L, 4L, 1)));

        salesFacade.decrementForRefundQuietly(100L, 55L);

        verify(salesCountService).applyDecrement(100L, 1L, 55L, 3L, 2);
        verify(salesCountService, never()).applyDecrement(eq(100L), eq(2L), eq(66L), eq(4L), anyInt());
        verifyNoInteractions(consistencyTaskService);
    }

    @Test
    @DisplayName("回减同 SKU 多条明细 → 全部应用")
    void applyDecrement_allMatchingSkuItems_processed() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Arrays.asList(item(1L, 55L, 3L, 2), item(2L, 55L, 3L, 1)));

        salesFacade.applyDecrement(100L, 55L);

        verify(salesCountService).applyDecrement(100L, 1L, 55L, 3L, 2);
        verify(salesCountService).applyDecrement(100L, 2L, 55L, 3L, 1);
    }

    @Test
    @DisplayName("回减失败 → 入队 SALES_DECR，payload 带 orderId 与 skuId")
    void decrementForRefundQuietly_failure_enqueuesSalesDecr() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Collections.singletonList(item(1L, 55L, 3L, 2)));
        when(salesCountService.applyDecrement(100L, 1L, 55L, 3L, 2))
                .thenThrow(new RuntimeException("spu missing"));

        assertDoesNotThrow(() -> salesFacade.decrementForRefundQuietly(100L, 55L));

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(consistencyTaskService).enqueue(eq(ConsistencyTaskType.SALES_DECR),
                eq("SALES_DECR:100:55"), eq("100"), payloadCap.capture());
        assertEquals("100", payloadCap.getValue().get("orderId"));
        assertEquals("55", payloadCap.getValue().get("skuId"));
    }

    @Test
    @DisplayName("回减入队失败 → 吞掉异常不阻断退款主流程")
    void decrementForRefundQuietly_enqueueFailure_swallowed() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Collections.singletonList(item(1L, 55L, 3L, 2)));
        when(salesCountService.applyDecrement(100L, 1L, 55L, 3L, 2))
                .thenThrow(new RuntimeException("spu missing"));
        doThrow(new RuntimeException("db down")).when(consistencyTaskService).enqueue(any(), any(), any(), any());

        assertDoesNotThrow(() -> salesFacade.decrementForRefundQuietly(100L, 55L));
    }

    @Test
    @DisplayName("空订单/无明细/非法明细 → 安全跳过")
    void applyIncrement_emptyOrInvalidItems_noop() {
        salesFacade.applyIncrement(null);
        salesFacade.applyIncrement(100L);
        verifyNoInteractions(salesCountService);

        when(mallOrderItemMapper.listByOrderId(100L)).thenReturn(Collections.singletonList(
                MallOrderItem.builder().id(1L).skuId(55L).spuId(3L).qty(0).build()));
        salesFacade.applyIncrement(100L);
        verifyNoInteractions(salesCountService);
        verifyNoInteractions(consistencyTaskService);
    }

    @Test
    @DisplayName("无匹配 SKU 的回减 → 不调用销量服务、不入队")
    void applyDecrement_noMatchingSku_noop() {
        when(mallOrderItemMapper.listByOrderId(100L))
                .thenReturn(Collections.singletonList(item(1L, 66L, 4L, 1)));

        salesFacade.applyDecrement(100L, 55L);

        verifyNoInteractions(salesCountService);
        verifyNoInteractions(consistencyTaskService);
    }
}
