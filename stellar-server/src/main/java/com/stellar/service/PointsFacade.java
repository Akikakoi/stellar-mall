package com.stellar.service;

import com.stellar.consistency.ConsistencyTaskType;
import com.stellar.entity.MallOrder;
import com.stellar.mapper.MallOrderMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.HashMap;
import java.util.Map;

/**
 * 积分操作统一收口（Facade）。
 *
 * 背景：积分是辅助系统，任何积分操作失败都不应阻断业务主流程（支付/取消/退款），
 * 但"吞掉异常"不等于"丢了就算了"——失败意味着资损（用户积分丢失/销量不涨），
 * 因此失败时：1) 保留 [POINTS_LOSS] 关键字告警日志；2) 写入最终一致性补偿任务，
 * 由后台处理器按指数退避重试（积分服务端各操作均已幂等）。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class PointsFacade {

    private final PointsService pointsService;
    private final MallOrderMapper mallOrderMapper;
    private final ConsistencyTaskService consistencyTaskService;

    /** 支付成功后发放订单奖励积分（静默，失败入队补偿）。 */
    public void earnForOrderQuietly(Long userId, Long orderId, BigDecimal payAmount) {
        Map<String, Object> payload = basePayload(userId, orderId);
        payload.put("payAmount", payAmount == null ? null : payAmount.toPlainString());
        quietly("支付后发放订单奖励积分", ConsistencyTaskType.POINTS_EARN,
                "POINTS_EARN:" + orderId, userId, orderId, payload, false,
                () -> pointsService.earnByOrder(userId, orderId, payAmount));
    }

    /** 支付成功后将冻结的抵扣积分转为实际消费（静默，失败入队补偿）。 */
    public void consumeFrozenForOrderQuietly(Long userId, Long orderId) {
        quietly("支付后扣减冻结积分", ConsistencyTaskType.POINTS_CONSUME,
                "POINTS_CONSUME:" + orderId, userId, orderId, basePayload(userId, orderId), false,
                () -> pointsService.consumeFrozenPointsForOrder(userId, orderId));
    }

    /** 取消订单后解冻积分（静默，失败入队补偿）。 */
    public void unfreezeForOrderQuietly(Long userId, Long orderId) {
        quietly("取消订单解冻积分", ConsistencyTaskType.POINTS_UNFREEZE,
                "POINTS_UNFREEZE:" + orderId, userId, orderId, basePayload(userId, orderId), false,
                () -> pointsService.unfreezePointsForOrder(userId, orderId));
    }

    /**
     * 下单事务回滚后的解冻补偿（afterCompletion 阶段主事务已结束）。
     * 失败时以独立事务入队，避免补偿任务跟随已回滚事务丢失。
     */
    public void unfreezeAfterRollbackQuietly(Long userId, Long orderId) {
        quietly("下单回滚后解冻积分", ConsistencyTaskType.POINTS_UNFREEZE,
                "POINTS_UNFREEZE:" + orderId, userId, orderId, basePayload(userId, orderId), true,
                () -> pointsService.unfreezePointsForOrder(userId, orderId));
    }

    /** 退款时收回订单赠送的奖励积分（静默，失败入队补偿）。 */
    public void reclaimEarnForOrderQuietly(Long userId, Long orderId) {
        quietly("退款收回订单奖励积分", ConsistencyTaskType.POINTS_RECLAIM,
                "POINTS_RECLAIM:" + orderId, userId, orderId, basePayload(userId, orderId), false,
                () -> pointsService.reclaimOrderEarnPoints(userId, orderId));
    }

    /**
     * 退款时按比例退还抵扣积分（静默，失败入队补偿）。
     *
     * 比例口径：售后退款金额与订单实付金额（payAmount）同口径 —— 积分抵扣只是支付手段，
     * 全额退款应退还全部抵扣积分；若以 (payAmount + pointsAmount) 作分母，
     * 全额退款比例 < 1，积分退不全。
     *
     * @param refundKey 售后单维度幂等键（通常为售后单 id）
     */
    public void refundForOrderQuietly(Long userId, Long orderId, BigDecimal refundAmount, String refundKey) {
        String effectiveKey = (refundKey == null || refundKey.isBlank())
                ? "ORDER" : refundKey.trim();
        Map<String, Object> payload = basePayload(userId, orderId);
        payload.put("refundAmount", refundAmount == null ? null : refundAmount.toPlainString());
        payload.put("refundKey", effectiveKey);
        String bizKey = "POINTS_REFUND:" + orderId + ":" + effectiveKey;
        try {
            MallOrder order = mallOrderMapper.getById(orderId);
            if (order == null) return;
            BigDecimal refundRatio = calculateRefundRatio(order, refundAmount);
            if (refundRatio == null) return;
            payload.put("refundRatio", refundRatio.toPlainString());
            pointsService.refundPointsForOrder(userId, orderId, refundRatio, effectiveKey);
        } catch (Exception e) {
            log.error("[POINTS_LOSS] 退款退还抵扣积分失败（退款主流程不受影响），已转补偿任务: "
                            + "userId={}, orderId={}, refundKey={}, refundAmount={}",
                    userId, orderId, effectiveKey, refundAmount, e);
            enqueueQuietly(ConsistencyTaskType.POINTS_REFUND, bizKey, userId, orderId, payload, false);
        }
    }

    /**
     * 计算退款积分比例（0~1）；订单无需退积分或分母非法时返回 null。
     */
    public static BigDecimal calculateRefundRatio(MallOrder order, BigDecimal refundAmount) {
        if (order == null) return null;
        int pointsDeducted = order.getPointsDeducted() != null ? order.getPointsDeducted() : 0;
        if (pointsDeducted <= 0) return null;

        BigDecimal orderPayAmount = order.getPayAmount() != null ? order.getPayAmount() : BigDecimal.ZERO;
        BigDecimal pointsAmount = order.getPointsAmount() != null ? order.getPointsAmount() : BigDecimal.ZERO;
        BigDecimal ratioDenominator = orderPayAmount.compareTo(BigDecimal.ZERO) > 0
                ? orderPayAmount
                : orderPayAmount.add(pointsAmount);
        if (ratioDenominator.compareTo(BigDecimal.ZERO) <= 0) return null;

        BigDecimal amount = refundAmount != null ? refundAmount : BigDecimal.ZERO;
        BigDecimal refundRatio = amount.divide(ratioDenominator, 4, RoundingMode.HALF_UP);
        if (refundRatio.compareTo(BigDecimal.ONE) > 0) {
            refundRatio = BigDecimal.ONE;
        }
        return refundRatio;
    }

    private Map<String, Object> basePayload(Long userId, Long orderId) {
        Map<String, Object> payload = new HashMap<>();
        payload.put("userId", userId == null ? null : String.valueOf(userId));
        payload.put("orderId", orderId == null ? null : String.valueOf(orderId));
        return payload;
    }

    private void quietly(String action, ConsistencyTaskType type, String bizKey,
                         Long userId, Long orderId, Map<String, Object> payload,
                         boolean standalone, Runnable task) {
        try {
            task.run();
        } catch (Exception e) {
            log.error("[POINTS_LOSS] {}失败（业务主流程不受影响），已转补偿任务: userId={}, orderId={}, bizKey={}",
                    action, userId, orderId, bizKey, e);
            enqueueQuietly(type, bizKey, userId, orderId, payload, standalone);
        }
    }

    private void enqueueQuietly(ConsistencyTaskType type, String bizKey, Long userId, Long orderId,
                                Map<String, Object> payload, boolean standalone) {
        try {
            String bizId = orderId == null ? null : String.valueOf(orderId);
            if (standalone) {
                consistencyTaskService.enqueueInNewTransaction(type, bizKey, bizId, payload);
            } else {
                consistencyTaskService.enqueue(type, bizKey, bizId, payload);
            }
        } catch (Exception enqueueError) {
            log.error("[POINTS_LOSS] 补偿任务入队失败，需人工核对: type={}, bizKey={}, userId={}, orderId={}",
                    type, bizKey, userId, orderId, enqueueError);
        }
    }
}
