package com.stellar.validation;

import com.stellar.entity.Sku;
import com.stellar.entity.StockLog;
import com.stellar.exception.BaseException;
import com.stellar.mapper.SkuMapper;
import com.stellar.mapper.StockLogMapper;
import com.stellar.service.impl.InventoryServiceImpl;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

/**
 * 批量库存调整入参防御：格式错误/越界/超长/超大列表都应在触达数据库前抛业务异常，而不是 NPE/NumberFormatException 的 500。
 */
class InventoryBatchValidationTest {

    private SkuMapper skuMapper;
    private StockLogMapper stockLogMapper;
    private InventoryServiceImpl inventoryService;

    @BeforeEach
    void setUp() {
        skuMapper = mock(SkuMapper.class);
        stockLogMapper = mock(StockLogMapper.class);
        inventoryService = new InventoryServiceImpl(skuMapper, stockLogMapper);
    }

    private Map<String, Object> item(Object skuId, Object delta, Object warnStock, Object remark) {
        Map<String, Object> map = new HashMap<>();
        if (skuId != null) {
            map.put("skuId", skuId);
        }
        if (delta != null) {
            map.put("delta", delta);
        }
        if (warnStock != null) {
            map.put("warnStock", warnStock);
        }
        if (remark != null) {
            map.put("remark", remark);
        }
        return map;
    }

    private void assertRejected(List<Map<String, Object>> items, String messagePart) {
        BaseException ex = assertThrows(BaseException.class, () -> inventoryService.batchUpdateStock(items));
        assertTrue(ex.getMessage() != null && ex.getMessage().contains(messagePart),
                "期望异常信息包含「" + messagePart + "」，实际：" + ex.getMessage());
        verifyNoInteractions(skuMapper, stockLogMapper);
    }

    @Test
    void nullOrEmptyBatch_isNoop() {
        inventoryService.batchUpdateStock(null);
        inventoryService.batchUpdateStock(Collections.emptyList());
        verifyNoInteractions(skuMapper, stockLogMapper);
    }

    @Test
    void oversizedBatch_isRejectedBeforeDb() {
        List<Map<String, Object>> items = new ArrayList<>();
        for (int i = 1; i <= 501; i++) {
            items.add(item((long) i, 1, null, null));
        }
        assertRejected(items, "不能超过500条");
    }

    @Test
    void nullItem_isRejected() {
        assertRejected(Collections.singletonList(null), "第1条库存调整数据不能为空");
    }

    @Test
    void missingOrMalformedSkuId_isRejected() {
        assertRejected(List.of(item(null, 1, null, null)), "缺少 skuId");
        assertRejected(List.of(item("abc", 1, null, null)), "skuId 格式不正确");
        assertRejected(List.of(item(0, 1, null, null)), "skuId 必须为正整数");
        assertRejected(List.of(item(-5, 1, null, null)), "skuId 必须为正整数");
        // 小数 skuId 不能被静默截断
        assertRejected(List.of(item(1.5, 1, null, null)), "skuId 格式不正确");
        // 越界数字同样不能溢出截断
        assertRejected(List.of(item("999999999999999999999", 1, null, null)), "skuId 格式不正确");
    }

    @Test
    void malformedOrOutOfRangeDelta_isRejected() {
        assertRejected(List.of(item(1L, "xyz", null, null)), "delta 格式不正确");
        assertRejected(List.of(item(1L, 1_000_001, null, null)), "库存调整量超出范围");
        assertRejected(List.of(item(1L, -1_000_001, null, null)), "库存调整量超出范围");
        assertRejected(List.of(item(1L, 2.5, null, null)), "delta 格式不正确");
    }

    @Test
    void malformedOrOutOfRangeWarnStock_isRejected() {
        assertRejected(List.of(item(1L, 1, "bad", null)), "warnStock 格式不正确");
        assertRejected(List.of(item(1L, 1, -1, null)), "预警库存超出范围");
        assertRejected(List.of(item(1L, 1, 1_000_001, null)), "预警库存超出范围");
    }

    @Test
    void overlongRemark_isRejected() {
        assertRejected(List.of(item(1L, 1, null, "r".repeat(256))), "备注长度不能超过255个字符");
    }

    @Test
    void malformedItemInLaterRow_reportsRowNumber() {
        List<Map<String, Object>> items = List.of(
                item(1L, 1, null, "ok"),
                item("bad-sku", 1, null, null)
        );
        BaseException ex = assertThrows(BaseException.class, () -> inventoryService.batchUpdateStock(items));
        assertTrue(ex.getMessage().contains("第2条"), "异常信息应指出第几条：" + ex.getMessage());
        verifyNoInteractions(skuMapper, stockLogMapper);
    }
}
