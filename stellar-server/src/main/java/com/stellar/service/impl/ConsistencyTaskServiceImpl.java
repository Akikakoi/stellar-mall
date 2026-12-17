package com.stellar.service.impl;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.stellar.consistency.ConsistencyTaskType;
import com.stellar.entity.ConsistencyTask;
import com.stellar.json.JacksonObjectMapper;
import com.stellar.mapper.ConsistencyTaskMapper;
import com.stellar.result.PageResult;
import com.stellar.service.ConsistencyTaskService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Slf4j
@Service
@RequiredArgsConstructor
public class ConsistencyTaskServiceImpl implements ConsistencyTaskService {

    private static final ObjectMapper MAPPER = new JacksonObjectMapper();
    private static final int DEFAULT_MAX_ATTEMPT = 5;

    private final ConsistencyTaskMapper taskMapper;

    @Override
    @Transactional(propagation = Propagation.REQUIRED, rollbackFor = Exception.class)
    public Long enqueue(ConsistencyTaskType type, String bizKey, String bizId, Map<String, Object> payload) {
        return doEnqueue(type, bizKey, bizId, payload);
    }

    @Override
    @Transactional(propagation = Propagation.REQUIRES_NEW, rollbackFor = Exception.class)
    public Long enqueueInNewTransaction(ConsistencyTaskType type, String bizKey, String bizId,
                                        Map<String, Object> payload) {
        return doEnqueue(type, bizKey, bizId, payload);
    }

    private Long doEnqueue(ConsistencyTaskType type, String bizKey, String bizId,
                           Map<String, Object> payload) {
        if (type == null) {
            throw new IllegalArgumentException("补偿任务类型不能为空");
        }
        if (bizKey == null || bizKey.isBlank()) {
            throw new IllegalArgumentException("补偿任务 bizKey 不能为空");
        }
        ConsistencyTask existing = taskMapper.getByBizKey(bizKey);
        if (existing != null) {
            log.info("[ConsistencyTask] 补偿任务已存在，跳过重复入队: bizKey={}, id={}", bizKey, existing.getId());
            return existing.getId();
        }
        LocalDateTime now = LocalDateTime.now();
        ConsistencyTask task = ConsistencyTask.builder()
                .taskType(type.name())
                .bizKey(bizKey)
                .bizId(bizId)
                .payloadJson(toJson(payload))
                .status(ConsistencyTask.STATUS_PENDING)
                .retryCount(0)
                .maxAttempt(DEFAULT_MAX_ATTEMPT)
                .nextRetryTime(now)
                .createTime(now)
                .updateTime(now)
                .build();
        try {
            taskMapper.insert(task);
            log.warn("[ConsistencyTask] 已入队补偿任务: type={}, bizKey={}, id={}", type, bizKey, task.getId());
            return task.getId();
        } catch (DataIntegrityViolationException e) {
            ConsistencyTask again = taskMapper.getByBizKey(bizKey);
            if (again != null) {
                log.info("[ConsistencyTask] 并发重复入队，复用已有任务: bizKey={}, id={}", bizKey, again.getId());
                return again.getId();
            }
            throw e;
        }
    }

    private static String toJson(Map<String, Object> payload) {
        if (payload == null || payload.isEmpty()) {
            return "{}";
        }
        try {
            return MAPPER.writeValueAsString(payload);
        } catch (Exception e) {
            throw new IllegalArgumentException("补偿任务 payload 序列化失败", e);
        }
    }

    @Override
    public PageResult pageTasks(int page, int pageSize, Integer status, String taskType, String bizId) {
        int p = page <= 0 ? 1 : page;
        int ps = pageSize <= 0 ? 20 : pageSize;
        long total = taskMapper.countFiltered(status, taskType, bizId);
        List<ConsistencyTask> records = total == 0
                ? java.util.Collections.emptyList()
                : taskMapper.pageFiltered((p - 1) * ps, ps, status, taskType, bizId);
        return new PageResult(total, records == null ? java.util.Collections.emptyList() : records);
    }

    @Override
    public Map<String, Long> stats() {
        Map<String, Long> res = new HashMap<>();
        res.put("total", taskMapper.countAll());
        res.put("pending", taskMapper.countByStatus(ConsistencyTask.STATUS_PENDING));
        res.put("processing", taskMapper.countByStatus(ConsistencyTask.STATUS_PROCESSING));
        res.put("success", taskMapper.countByStatus(ConsistencyTask.STATUS_SUCCESS));
        res.put("dead", taskMapper.countByStatus(ConsistencyTask.STATUS_DEAD));
        return res;
    }
}
