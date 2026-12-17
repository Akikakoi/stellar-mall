package com.stellar.service;

import com.stellar.consistency.ConsistencyTaskType;
import com.stellar.entity.MallOrderItem;
import com.stellar.mapper.MallOrderItemMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 销量副作用统一收口（Facade）。
 * 销量是派生指标，失败不阻断支付/退款主流程；但失败必须落补偿任务，
 * 通过销量台账（stellar_sales_ledger）保证补偿重试的 exactly-once 语义。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class SalesFacade {

    private final SalesCountService salesCountService;
    private final MallOrderItemMapper mallOrderItemMapper;
    private final ConsistencyTaskService consistencyTaskService;

    /** 支付成功后累加订单销量（静默，失败入队补偿）。 */
    public void incrementForOrderQuietly(Long orderId) {
        try {
            applyIncrement(orderId);
        } catch (Exception e) {
            log.error("[SALES_LOSS] 销量累加失败（支付不受影响），已转补偿任务: orderId={}", orderId, e);
            enqueueQuietly(ConsistencyTaskType.SALES_INCR,
                    "SALES_INCR:" + orderId, orderId, payloadOrder(orderId));
        }
    }

    /** 退款确认后回减销量（静默，失败入队补偿）。 */
    public void decrementForRefundQuietly(Long orderId, Long skuId) {
        try {
            applyDecrement(orderId, skuId);
        } catch (Exception e) {
            log.error("[SALES_LOSS] 退款销量回减失败（退款主流程不受影响），已转补偿任务: orderId={}, skuId={}",
                    orderId, skuId, e);
            Map<String, Object> payload = new HashMap<>();
            payload.put("orderId", String.valueOf(orderId));
            payload.put("skuId", String.valueOf(skuId));
            enqueueQuietly(ConsistencyTaskType.SALES_DECR,
                    "SALES_DECR:" + orderId + ":" + skuId, orderId, payload);
        }
    }

    /** 立即累加订单内所有商品销量；任一条失败抛出异常（已成功的条目由台账防重）。 */
    public void applyIncrement(Long orderId) {
        if (orderId == null) return;
        List<MallOrderItem> items = mallOrderItemMapper.listByOrderId(orderId);
        if (items == null || items.isEmpty()) return;
        RuntimeException firstError = null;
        for (MallOrderItem item : items) {
            if (item == null || item.getId() == null || item.getSpuId() == null
                    || item.getQty() == null || item.getQty() <= 0) {
                continue;
            }
            try {
                salesCountService.applyIncrement(orderId, item.getId(), item.getSpuId(), item.getQty());
            } catch (Exception e) {
                if (firstError == null) {
                    firstError = new IllegalStateException("订单 " + orderId + " 销量累加部分失败", e);
                }
            }
        }
        if (firstError != null) {
            throw firstError;
        }
    }

    /** 立即回减指定 SKU 的销量；失败抛出异常（已成功的条目由台账防重）。 */
    public void applyDecrement(Long orderId, Long skuId) {
        if (orderId == null || skuId == null) return;
        List<MallOrderItem> items = mallOrderItemMapper.listByOrderId(orderId);
        if (items == null || items.isEmpty()) return;
        RuntimeException firstError = null;
        for (MallOrderItem item : items) {
            if (item == null || !skuId.equals(item.getSkuId()) || item.getId() == null
                    || item.getSpuId() == null || item.getQty() == null || item.getQty() <= 0) {
                continue;
            }
            try {
                salesCountService.applyDecrement(orderId, item.getId(), skuId, item.getSpuId(), item.getQty());
            } catch (Exception e) {
                if (firstError == null) {
                    firstError = new IllegalStateException("订单 " + orderId + " SKU " + skuId + " 销量回减失败", e);
                }
            }
        }
        if (firstError != null) {
            throw firstError;
        }
    }

    private Map<String, Object> payloadOrder(Long orderId) {
        Map<String, Object> payload = new HashMap<>();
        payload.put("orderId", String.valueOf(orderId));
        return payload;
    }

    private void enqueueQuietly(ConsistencyTaskType type, String bizKey, Long orderId,
                                Map<String, Object> payload) {
        try {
            consistencyTaskService.enqueue(type, bizKey, orderId == null ? null : String.valueOf(orderId), payload);
        } catch (Exception enqueueError) {
            log.error("[CONSISTENCY_CRITICAL] 销量补偿任务入队失败，需人工核对: type={}, bizKey={}, orderId={}",
                    type, bizKey, orderId, enqueueError);
        }
    }
}
