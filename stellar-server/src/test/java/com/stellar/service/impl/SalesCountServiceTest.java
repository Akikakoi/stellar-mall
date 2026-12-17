package com.stellar.service.impl;

import com.stellar.entity.SalesLedger;
import com.stellar.mapper.SalesLedgerMapper;
import com.stellar.mapper.SpuMapper;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataIntegrityViolationException;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
@DisplayName("SalesCountService — 销量台账保证幂等")
class SalesCountServiceTest {

    @Mock private SalesLedgerMapper salesLedgerMapper;
    @Mock private SpuMapper spuMapper;

    @InjectMocks
    private SalesCountServiceImpl salesCountService;

    private SalesLedger existing(String bizKey) {
        return SalesLedger.builder().id(1L).bizKey(bizKey).orderId(1L).spuId(3L).qty(2).build();
    }

    @Test
    @DisplayName("累加首次执行 → 写台账并更新 SPU 销量")
    void applyIncrement_firstApply_writesLedgerAndUpdatesSpu() {
        when(salesLedgerMapper.getByBizKey("INCR:1:2:3")).thenReturn(null);
        when(spuMapper.incrSaleCount(3L, 2)).thenReturn(1);

        assertTrue(salesCountService.applyIncrement(1L, 2L, 3L, 2));

        ArgumentCaptor<SalesLedger> cap = ArgumentCaptor.forClass(SalesLedger.class);
        verify(salesLedgerMapper).insert(cap.capture());
        assertEquals("INCR:1:2:3", cap.getValue().getBizKey());
        assertEquals(SalesLedger.OP_INCR, cap.getValue().getOpType());
        assertEquals(1L, cap.getValue().getOrderId());
        assertEquals(3L, cap.getValue().getSpuId());
        assertEquals(2, cap.getValue().getQty());
        assertNotNull(cap.getValue().getCreateTime());
        verify(spuMapper).incrSaleCount(3L, 2);
    }

    @Test
    @DisplayName("累加台账已存在 → 跳过重复执行")
    void applyIncrement_duplicateLedger_skips() {
        when(salesLedgerMapper.getByBizKey("INCR:1:2:3")).thenReturn(existing("INCR:1:2:3"));

        assertFalse(salesCountService.applyIncrement(1L, 2L, 3L, 2));

        verify(salesLedgerMapper, never()).insert(any());
        verify(spuMapper, never()).incrSaleCount(anyLong(), anyInt());
    }

    @Test
    @DisplayName("累加并发唯一键冲突且台账已存在 → 视为已应用，跳过")
    void applyIncrement_uniqueViolationAfterConcurrentApply_skips() {
        when(salesLedgerMapper.getByBizKey("INCR:1:2:3"))
                .thenReturn(null, existing("INCR:1:2:3"));
        doThrow(new DataIntegrityViolationException("dup")).when(salesLedgerMapper).insert(any());

        assertFalse(salesCountService.applyIncrement(1L, 2L, 3L, 2));

        verify(salesLedgerMapper, times(2)).getByBizKey("INCR:1:2:3");
        verify(spuMapper, never()).incrSaleCount(anyLong(), anyInt());
    }

    @Test
    @DisplayName("累加写入台账遇非重复完整性异常 → 原样抛出")
    void applyIncrement_otherIntegrityViolation_rethrows() {
        when(salesLedgerMapper.getByBizKey("INCR:1:2:3")).thenReturn(null);
        doThrow(new DataIntegrityViolationException("other"))
                .when(salesLedgerMapper).insert(any());

        assertThrows(DataIntegrityViolationException.class,
                () -> salesCountService.applyIncrement(1L, 2L, 3L, 2));
        verify(spuMapper, never()).incrSaleCount(anyLong(), anyInt());
    }

    @Test
    @DisplayName("累加时 SPU 不存在 → 抛出异常（事务回滚台账）")
    void applyIncrement_spuMissing_throws() {
        when(salesLedgerMapper.getByBizKey("INCR:1:2:3")).thenReturn(null);
        when(spuMapper.incrSaleCount(3L, 2)).thenReturn(0);

        IllegalStateException ex = assertThrows(IllegalStateException.class,
                () -> salesCountService.applyIncrement(1L, 2L, 3L, 2));
        assertTrue(ex.getMessage().contains("SPU"), "实际: " + ex.getMessage());
    }

    @Test
    @DisplayName("累加非法参数 → 返回 false 且不访问数据库")
    void applyIncrement_invalidArgs_noop() {
        assertFalse(salesCountService.applyIncrement(null, 2L, 3L, 1));
        assertFalse(salesCountService.applyIncrement(1L, null, 3L, 1));
        assertFalse(salesCountService.applyIncrement(1L, 2L, null, 1));
        assertFalse(salesCountService.applyIncrement(1L, 2L, 3L, 0));
        verifyNoInteractions(salesLedgerMapper, spuMapper);
    }

    @Test
    @DisplayName("回减首次执行 → 写 DECR 台账并回减 SPU 销量")
    void applyDecrement_firstApply_writesLedgerAndUpdatesSpu() {
        when(salesLedgerMapper.getByBizKey("DECR:1:2:10:3")).thenReturn(null);
        when(spuMapper.decrSaleCount(3L, 2)).thenReturn(1);

        assertTrue(salesCountService.applyDecrement(1L, 2L, 10L, 3L, 2));

        ArgumentCaptor<SalesLedger> cap = ArgumentCaptor.forClass(SalesLedger.class);
        verify(salesLedgerMapper).insert(cap.capture());
        assertEquals("DECR:1:2:10:3", cap.getValue().getBizKey());
        assertEquals(SalesLedger.OP_DECR, cap.getValue().getOpType());
        assertEquals(1L, cap.getValue().getOrderId());
        assertEquals(3L, cap.getValue().getSpuId());
        assertEquals(2, cap.getValue().getQty());
        verify(spuMapper).decrSaleCount(3L, 2);
    }

    @Test
    @DisplayName("回减台账已存在 → 跳过重复执行")
    void applyDecrement_duplicateLedger_skips() {
        when(salesLedgerMapper.getByBizKey("DECR:1:2:10:3")).thenReturn(existing("DECR:1:2:10:3"));

        assertFalse(salesCountService.applyDecrement(1L, 2L, 10L, 3L, 2));

        verify(salesLedgerMapper, never()).insert(any());
        verify(spuMapper, never()).decrSaleCount(anyLong(), anyInt());
    }

    @Test
    @DisplayName("回减时 SPU 不存在 → 抛出异常（事务回滚台账）")
    void applyDecrement_spuMissing_throws() {
        when(salesLedgerMapper.getByBizKey("DECR:1:2:10:3")).thenReturn(null);
        when(spuMapper.decrSaleCount(3L, 2)).thenReturn(0);

        IllegalStateException ex = assertThrows(IllegalStateException.class,
                () -> salesCountService.applyDecrement(1L, 2L, 10L, 3L, 2));
        assertTrue(ex.getMessage().contains("SPU"), "实际: " + ex.getMessage());
    }

    @Test
    @DisplayName("回减非法参数 → 返回 false 且不访问数据库")
    void applyDecrement_invalidArgs_noop() {
        assertFalse(salesCountService.applyDecrement(null, 2L, 10L, 3L, 1));
        assertFalse(salesCountService.applyDecrement(1L, null, 10L, 3L, 1));
        assertFalse(salesCountService.applyDecrement(1L, 2L, null, 3L, 1));
        assertFalse(salesCountService.applyDecrement(1L, 2L, 10L, null, 1));
        assertFalse(salesCountService.applyDecrement(1L, 2L, 10L, 3L, -1));
        verifyNoInteractions(salesLedgerMapper, spuMapper);
    }
}
