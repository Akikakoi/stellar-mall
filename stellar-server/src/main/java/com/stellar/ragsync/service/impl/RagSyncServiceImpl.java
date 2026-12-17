package com.stellar.ragsync.service.impl;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.stellar.json.JacksonObjectMapper;
import com.stellar.entity.RagSyncOutbox;
import com.stellar.entity.Spu;
import com.stellar.ragsync.client.RagSyncClient;
import com.stellar.ragsync.config.RagSyncProperties;
import com.stellar.ragsync.mapper.RagSyncOutboxMapper;
import com.stellar.ragsync.service.RagSyncService;
import com.stellar.result.PageResult;
import com.stellar.service.SpuService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Slf4j
@Service
@RequiredArgsConstructor
public class RagSyncServiceImpl implements RagSyncService {

    private static final ObjectMapper MAPPER = new JacksonObjectMapper();
    /** 单条 outbox 处理租约时长（分钟）：进程崩溃后租约到期可被其他轮次回收。 */
    private static final long LEASE_MINUTES = 5L;
    private static final long BACKOFF_BASE_SECONDS = 30L;
    private static final long BACKOFF_MAX_SECONDS = 3600L;

    private final RagSyncOutboxMapper outboxMapper;
    private final RagSyncClient ragSyncClient;
    private final RagSyncProperties properties;
    @Lazy @Autowired
    private SpuService spuService;

    // ===================== 入队 =====================

    @Override
    @Transactional(rollbackFor = Exception.class)
    public Long enqueueSpuSync(Long spuId, String opType) {
        if (spuId == null) throw new IllegalArgumentException("enqueueSpuSync spuId 为空");
        RagSyncOutbox box = newOutbox("SPU", spuId, opType == null ? "SAVE" : opType);
        // 最小 payload 快照，不额外查 DB（调用方在同一事务内）
        Map<String, Object> snap = new HashMap<>();
        snap.put("spu_id", spuId);
        snap.put("op_type", opType);
        box.setPayloadJson(toJson(snap));
        outboxMapper.insert(box);
        log.info("[RagSyncService] enqueue SPU id={}, opType={}, outboxId={}",
                spuId, opType, box.getId());
        return box.getId();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public Long enqueueDocSync(String docId, String docType, String title,
                               String contentMd, String opType, int status, String tags) {
        if (docId == null || docId.isEmpty()) throw new IllegalArgumentException("enqueueDocSync docId 为空");
        // biz_id 列 NOT NULL，而文档 docId 是字符串：用稳定哈希占位，真实 doc_id 仍保存在 payloadJson
        long syntheticBizId = Math.abs((long) docId.hashCode());
        RagSyncOutbox box = newOutbox(docType == null || docType.isEmpty() ? "DOC" : docType,
                syntheticBizId, opType == null ? "SAVE" : opType);
        // doc 的 doc_id 是字符串，不是 Long，存进 payloadJson
        Map<String, Object> snap = new HashMap<>();
        snap.put("doc_id", docId);
        snap.put("doc_type", box.getBizType());
        snap.put("title", title);
        snap.put("content_md", contentMd != null ? contentMd : "");
        snap.put("status", status);
        if (tags != null && !tags.isEmpty()) snap.put("tags", tags);
        box.setPayloadJson(toJson(snap));
        outboxMapper.insert(box);
        log.info("[RagSyncService] enqueue DOC docId={}, docType={}, opType={}, outboxId={}",
                docId, docType, opType, box.getId());
        return box.getId();
    }

    private static String toJson(Object obj) {
        try {
            return MAPPER.writeValueAsString(obj);
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw new RuntimeException("JSON serialization failed", e);
        }
    }

    private RagSyncOutbox newOutbox(String bizType, Long bizId, String opType) {
        RagSyncOutbox box = new RagSyncOutbox();
        box.setBizType(bizType);
        box.setBizId(bizId);
        box.setOpType(opType);
        box.setSynced(0);
        box.setFailed(0);
        box.setRetryCount(0);
        box.setMaxAttempt(properties.getMaxAttempt() > 0 ? properties.getMaxAttempt() : 3);
        box.setLastErrorMsg("");
        box.setLockedUntil(null);
        box.setNextRetryTime(LocalDateTime.now());
        return box;
    }

    // ===================== 处理 =====================

    // 注意：本方法【故意不加 @Transactional】。中间的 ragSyncClient.syncSpu/syncDoc 是
    // 秒级远程向量化调用，事务会把 DB 连接占满整个调用时长（连接池耗尽 / 锁等待风险）。
    // 方法内所有写操作（markFailedOnce / markSynced）都是单行原子 UPDATE，各自独立提交，
    // 这正是 outbox 模式想要的增量提交语义：远程成功后即使本地标记失败，下次重试也可幂等覆盖。
    @Override
    public void processPendingOne(Long outboxId) {
        if (outboxId == null) return;
        RagSyncOutbox box = outboxMapper.getById(outboxId);
        if (box == null) {
            log.warn("[RagSyncService] 找不到 outbox id={}", outboxId);
            return;
        }
        if (Integer.valueOf(1).equals(box.getSynced()) || Integer.valueOf(1).equals(box.getFailed())) {
            return;
        }
        int preMaxAtt = box.getMaxAttempt() == null || box.getMaxAttempt() <= 0
                ? 3 : box.getMaxAttempt();
        int preRetryCnt = box.getRetryCount() == null ? 0 : box.getRetryCount();
        if (preRetryCnt >= preMaxAtt) {
            outboxMapper.markFailedOnce(box.getId(), preRetryCnt, LocalDateTime.now(),
                    box.getLastErrorMsg() == null ? "达到上限未再尝试" : box.getLastErrorMsg(), 1, null);
            return;
        }

        LocalDateTime claimTime = LocalDateTime.now();
        LocalDateTime lockedUntil = claimTime.plusMinutes(LEASE_MINUTES);
        if (outboxMapper.claimForProcessing(outboxId, claimTime, lockedUntil) == 0) {
            log.info("[RagSyncService] outbox 正被其他执行者处理或状态已变更，跳过: outboxId={}", outboxId);
            return;
        }
        RagSyncOutbox fresh = outboxMapper.getById(outboxId);
        if (fresh == null) return;
        if (Integer.valueOf(1).equals(fresh.getSynced()) || Integer.valueOf(1).equals(fresh.getFailed())) {
            return;
        }
        int maxAtt = fresh.getMaxAttempt() == null || fresh.getMaxAttempt() <= 0
                ? 3 : fresh.getMaxAttempt();
        int retryCnt = fresh.getRetryCount() == null ? 0 : fresh.getRetryCount();
        int newRetry = retryCnt + 1;
        try {
            String bizType = fresh.getBizType() == null ? "SPU" : fresh.getBizType().toUpperCase();
            switch (bizType) {
                case "SPU": {
                    Spu spu = spuService.getById(fresh.getBizId());
                    if (spu == null) {
                        throw new IllegalStateException("SPU id=" + fresh.getBizId() + " 不存在，无法同步");
                    }
                    ragSyncClient.syncSpu(spu);
                    break;
                }
                case "DOC":
                case "POLICY":
                case "COUPON":
                case "CATEGORY": {
                    Map<String, Object> payload = buildDocPayload(fresh);
                    ragSyncClient.syncDoc(payload);
                    break;
                }
                default:
                    throw new IllegalStateException("暂不支持 bizType=" + fresh.getBizType());
            }
            outboxMapper.markSynced(fresh.getId(), newRetry, LocalDateTime.now());
            log.info("[RagSyncService] 同步成功 outboxId={} bizType={} bizId={}",
                    fresh.getId(), fresh.getBizType(), fresh.getBizId());
        } catch (Exception e) {
            LocalDateTime failTime = LocalDateTime.now();
            log.warn("[RagSyncService] 同步失败 outboxId={} 第{}次：{}",
                    fresh.getId(), newRetry, e.getMessage());
            int failed = newRetry >= maxAtt ? 1 : 0;
            String err = e.getMessage();
            if (err == null || err.isBlank()) {
                err = e.getClass().getSimpleName();
            }
            if (err.length() > 1000) err = err.substring(0, 1000);
            LocalDateTime nextRetryTime = failed == 1
                    ? null : failTime.plusSeconds(backoffSeconds(newRetry));
            outboxMapper.markFailedOnce(fresh.getId(), newRetry, failTime, err, failed, nextRetryTime);
        }
    }

    private long backoffSeconds(int retryCount) {
        int exponent = Math.max(0, Math.min(retryCount - 1, 10));
        return Math.min(BACKOFF_BASE_SECONDS * (1L << exponent), BACKOFF_MAX_SECONDS);
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> buildDocPayload(RagSyncOutbox box) {
        Map<String, Object> payload = new HashMap<>();
        try {
            if (box.getPayloadJson() != null && !box.getPayloadJson().isEmpty()) {
                Map<String, Object> snap = MAPPER.readValue(box.getPayloadJson(), new TypeReference<Map<String, Object>>() {});
                if (snap != null) payload.putAll(snap);
            }
        } catch (Exception e) {
            log.warn("[RagSyncService] payloadJson 解析失败 outboxId={}", box.getId());
        }
        if (!payload.containsKey("doc_id")) {
            payload.put("doc_id", String.valueOf(box.getId()));
        }
        if (!payload.containsKey("content_md")) {
            payload.put("content_md", "(empty)");
        }
        return payload;
    }

    @Override
    public int processPendingBatch(int limit) {
        List<RagSyncOutbox> list = outboxMapper.listPending(
                limit <= 0 ? 100 : limit, LocalDateTime.now());
        if (list == null || list.isEmpty()) return 0;
        for (RagSyncOutbox b : list) {
            try {
                processPendingOne(b.getId());
            } catch (Exception e) {
                log.warn("[RagSyncService] 批量处理异常 outboxId={}：{}", b.getId(), e.getMessage());
            }
        }
        return list.size();
    }

    // ================= 管理端：分页查询 / 手动重发 =================

    @Override
    public PageResult listPendingPage(int page, int pageSize) {
        int p = (page <= 0) ? 1 : page;
        int ps = (pageSize <= 0) ? 20 : pageSize;
        long total = outboxMapper.countPending();
        List<RagSyncOutbox> records;
        if (total == 0) {
            records = new java.util.ArrayList<>();
        } else {
            records = outboxMapper.pagePending((p - 1) * ps, ps);
        }
        return new PageResult(total, records == null ? new java.util.ArrayList<>() : records);
    }

    // 同样不加事务：resetForRetry 是单行 UPDATE，先独立提交（用户点了重试就是明确意图），
    // 后续 processPendingOne 的远程调用与状态标记各自原子提交，避免事务包住远程调用。
    @Override
    public void retryOne(Long outboxId) {
        if (outboxId == null) return;
        RagSyncOutbox box = outboxMapper.getById(outboxId);
        if (box == null) return;
        LocalDateTime now = LocalDateTime.now();
        if (box.getLockedUntil() != null && box.getLockedUntil().isAfter(now)) {
            log.info("[RagSyncService] outbox 正在处理租约内，跳过硬重置: outboxId={}, lockedUntil={}",
                    outboxId, box.getLockedUntil());
            return;
        }
        int rows = outboxMapper.resetForRetry(outboxId, now);
        if (rows == 0) {
            log.info("[RagSyncService] outbox 状态已变更或正被处理，跳过重试: outboxId={}", outboxId);
            return;
        }
        processPendingOne(outboxId);
    }

    @Override
    public int cleanupSynced(int retentionDays) {
        if (retentionDays <= 0) return 0;
        LocalDateTime cutoff = LocalDateTime.now().minusDays(retentionDays);
        int deleted = outboxMapper.deleteSyncedBefore(cutoff);
        if (deleted > 0) {
            log.info("[RagSyncService] 已清理 {} 条超过 {} 天保留期的已同步 outbox", deleted, retentionDays);
        }
        return deleted;
    }

    @Override
    public PageResult listAllPageFiltered(int page, int pageSize,
                                          Integer status, String eventType, Long bizId) {
        int p = (page <= 0) ? 1 : page;
        int ps = (pageSize <= 0) ? 20 : pageSize;
        long total = outboxMapper.countAllFiltered(status, eventType, bizId);
        List<RagSyncOutbox> records;
        if (total == 0) {
            records = new java.util.ArrayList<>();
        } else {
            records = outboxMapper.pageAllFiltered((p - 1) * ps, ps, status, eventType, bizId);
        }
        return new PageResult(total, records == null ? new java.util.ArrayList<>() : records);
    }

    @Override
    public Map<String, Long> stats() {
        Map<String, Long> res = new HashMap<>();
        res.put("total", outboxMapper.countAll());
        res.put("synced", outboxMapper.countSynced());
        res.put("pending", outboxMapper.countPending());
        res.put("failed", outboxMapper.countFailed());
        return res;
    }
}
