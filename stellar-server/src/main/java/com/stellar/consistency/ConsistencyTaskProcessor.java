package com.stellar.consistency;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.stellar.entity.ConsistencyTask;
import com.stellar.entity.MallOrder;
import com.stellar.json.JacksonObjectMapper;
import com.stellar.mapper.ConsistencyTaskMapper;
import com.stellar.mapper.MallOrderMapper;
import com.stellar.service.PointsFacade;
import com.stellar.service.PointsService;
import com.stellar.service.SalesFacade;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.Collections;
import java.util.List;
import java.util.Map;

/**
 * 最终一致性补偿任务处理器。
 *
 * 任务执行不包裹整体事务：每个下游操作本身都是幂等的（积分流水/冻结净额、
 * 销量台账），执行成功后再标记任务成功；若在两者之间进程崩溃，
 * 租约超时后任务会被回收重试，再次执行不会重复生效。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class ConsistencyTaskProcessor {

    private static final ObjectMapper MAPPER = new JacksonObjectMapper();
    private static final int DEFAULT_BATCH = 50;
    private static final int STALE_LEASE_MINUTES = 10;
    private static final int ERROR_MAX_LENGTH = 1000;
    private static final long BACKOFF_BASE_SECONDS = 30L;
    private static final long BACKOFF_MAX_SECONDS = 3600L;

    private final ConsistencyTaskMapper taskMapper;
    private final PointsService pointsService;
    private final SalesFacade salesFacade;
    private final MallOrderMapper mallOrderMapper;

    /**
     * 处理一批到期任务。
     *
     * @return 本轮实际抢占执行的任务数
     */
    public int processDue(int limit) {
        LocalDateTime now = LocalDateTime.now();
        try {
            int recovered = taskMapper.resetStaleProcessing(now.minusMinutes(STALE_LEASE_MINUTES), now);
            if (recovered > 0) {
                log.warn("[ConsistencyTask] 回收租约超时的处理中任务: count={}", recovered);
            }
        } catch (Exception e) {
            log.error("[ConsistencyTask] 回收超时任务失败，本轮继续处理其他到期任务", e);
        }
        int batch = limit <= 0 ? DEFAULT_BATCH : limit;
        List<ConsistencyTask> due;
        try {
            due = taskMapper.listDue(now, batch);
        } catch (Exception e) {
            log.error("[ConsistencyTask] 查询到期任务失败", e);
            return 0;
        }
        if (due == null || due.isEmpty()) {
            return 0;
        }
        int processed = 0;
        for (ConsistencyTask task : due) {
            if (task == null || task.getId() == null) {
                continue;
            }
            try {
                if (processOne(task.getId())) {
                    processed++;
                }
            } catch (Exception e) {
                log.error("[ConsistencyTask] 任务处理过程异常: id={}", task.getId(), e);
            }
        }
        return processed;
    }

    /**
     * 管理员手动重试：重置为待处理后立即抢占执行一次。
     *
     * @return 是否实际执行（任务处于处理中或不存在时返回 false）
     */
    public boolean retryTask(Long id) {
        if (id == null) {
            return false;
        }
        try {
            int rows = taskMapper.resetForRetry(id, LocalDateTime.now());
            if (rows == 0) {
                log.info("[ConsistencyTask] 任务不存在或正在处理中，跳过手动重试: id={}", id);
                return false;
            }
            return processOne(id);
        } catch (Exception e) {
            log.error("[ConsistencyTask] 手动重试任务失败: id={}", id, e);
            return false;
        }
    }

    /**
     * 单任务处理：CAS 抢占 → 重读最新状态 → 执行 handler → 标记成功/失败。
     */
    public boolean processOne(Long id) {
        LocalDateTime claimTime = LocalDateTime.now();
        if (taskMapper.claim(id, claimTime) == 0) {
            return false;
        }
        ConsistencyTask fresh = taskMapper.getById(id);
        if (fresh == null) {
            return false;
        }
        int attempt = (fresh.getRetryCount() == null ? 0 : fresh.getRetryCount()) + 1;
        try {
            executeTask(fresh);
            taskMapper.markSuccess(id, attempt, LocalDateTime.now());
            log.info("[ConsistencyTask] 补偿任务执行成功: id={}, type={}, bizKey={}, attempt={}",
                    id, fresh.getTaskType(), fresh.getBizKey(), attempt);
            return true;
        } catch (Exception e) {
            LocalDateTime failTime = LocalDateTime.now();
            int maxAttempt = fresh.getMaxAttempt() == null || fresh.getMaxAttempt() <= 0
                    ? 5 : fresh.getMaxAttempt();
            boolean dead = attempt >= maxAttempt;
            int status = dead ? ConsistencyTask.STATUS_DEAD : ConsistencyTask.STATUS_PENDING;
            LocalDateTime nextRetryTime = dead ? failTime
                    : failTime.plusSeconds(backoffSeconds(attempt));
            String errorMsg = truncateError(errorMessage(e));
            taskMapper.markFailed(id, status, attempt, nextRetryTime, failTime, errorMsg);
            log.error("[ConsistencyTask] 补偿任务执行失败（已转{}）: id={}, type={}, bizKey={}, attempt={}/{}",
                    dead ? "人工介入" : "下次退避重试",
                    id, fresh.getTaskType(), fresh.getBizKey(), attempt, maxAttempt, e);
            return false;
        }
    }

    private void executeTask(ConsistencyTask task) {
        ConsistencyTaskType type = ConsistencyTaskType.from(task.getTaskType());
        Map<String, Object> payload = parsePayload(task.getPayloadJson());
        switch (type) {
            case POINTS_EARN: {
                Long userId = requireLong(payload, "userId");
                Long orderId = requireLong(payload, "orderId");
                BigDecimal payAmount = decimalValue(payload.get("payAmount"));
                pointsService.earnByOrder(userId, orderId, payAmount);
                break;
            }
            case POINTS_CONSUME: {
                Long userId = requireLong(payload, "userId");
                Long orderId = requireLong(payload, "orderId");
                pointsService.consumeFrozenPointsForOrder(userId, orderId);
                break;
            }
            case POINTS_UNFREEZE: {
                Long userId = requireLong(payload, "userId");
                Long orderId = requireLong(payload, "orderId");
                pointsService.unfreezePointsForOrder(userId, orderId);
                break;
            }
            case POINTS_RECLAIM: {
                Long userId = requireLong(payload, "userId");
                Long orderId = requireLong(payload, "orderId");
                pointsService.reclaimOrderEarnPoints(userId, orderId);
                break;
            }
            case POINTS_REFUND: {
                Long userId = requireLong(payload, "userId");
                Long orderId = requireLong(payload, "orderId");
                String rawKey = stringValue(payload.get("refundKey"));
                String refundKey = (rawKey == null || rawKey.isBlank()) ? "ORDER" : rawKey.trim();
                BigDecimal ratio = decimalValue(payload.get("refundRatio"));
                if (ratio == null) {
                    MallOrder order = mallOrderMapper.getById(orderId);
                    ratio = PointsFacade.calculateRefundRatio(order, decimalValue(payload.get("refundAmount")));
                }
                if (ratio == null || ratio.compareTo(BigDecimal.ZERO) <= 0) {
                    log.info("[ConsistencyTask] 退款积分比例无效或无需退积分，跳过: orderId={}, refundKey={}",
                            orderId, refundKey);
                    return;
                }
                pointsService.refundPointsForOrder(userId, orderId, ratio, refundKey);
                break;
            }
            case SALES_INCR: {
                Long orderId = requireLong(payload, "orderId");
                salesFacade.applyIncrement(orderId);
                break;
            }
            case SALES_DECR: {
                Long orderId = requireLong(payload, "orderId");
                Long skuId = requireLong(payload, "skuId");
                salesFacade.applyDecrement(orderId, skuId);
                break;
            }
            default:
                throw new IllegalArgumentException("不支持的补偿任务类型: " + task.getTaskType());
        }
    }

    private Map<String, Object> parsePayload(String payloadJson) {
        if (payloadJson == null || payloadJson.isBlank()) {
            return Collections.emptyMap();
        }
        try {
            Map<String, Object> parsed = MAPPER.readValue(payloadJson,
                    new TypeReference<Map<String, Object>>() {});
            return parsed == null ? Collections.emptyMap() : parsed;
        } catch (Exception e) {
            throw new IllegalArgumentException("补偿任务 payload 解析失败", e);
        }
    }

    private Long requireLong(Map<String, Object> payload, String key) {
        Long value = longValue(payload.get(key));
        if (value == null) {
            throw new IllegalArgumentException("补偿任务 payload 缺少字段: " + key);
        }
        return value;
    }

    private Long longValue(Object value) {
        if (value == null) return null;
        if (value instanceof Number) return ((Number) value).longValue();
        String s = String.valueOf(value).trim();
        if (s.isEmpty()) return null;
        return Long.parseLong(s);
    }

    private String stringValue(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    private BigDecimal decimalValue(Object value) {
        if (value == null) return null;
        if (value instanceof BigDecimal) return (BigDecimal) value;
        String s = String.valueOf(value).trim();
        if (s.isEmpty()) return null;
        return new BigDecimal(s);
    }

    private long backoffSeconds(int attempt) {
        int exponent = Math.max(0, Math.min(attempt - 1, 10));
        return Math.min(BACKOFF_BASE_SECONDS * (1L << exponent), BACKOFF_MAX_SECONDS);
    }

    private String errorMessage(Throwable e) {
        String msg = e.getMessage();
        if (msg == null || msg.isBlank()) {
            msg = e.getClass().getSimpleName();
        }
        Throwable root = e;
        while (root.getCause() != null && root.getCause() != root) {
            root = root.getCause();
        }
        String rootMsg = root.getMessage();
        if (root != e && rootMsg != null && !rootMsg.isBlank() && !msg.contains(rootMsg)) {
            msg = msg + ": " + rootMsg;
        }
        return msg;
    }

    private String truncateError(String msg) {
        if (msg == null) return "";
        return msg.length() <= ERROR_MAX_LENGTH ? msg : msg.substring(0, ERROR_MAX_LENGTH);
    }
}
