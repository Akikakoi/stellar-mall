package com.stellar.consistency;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 最终一致性补偿任务定时调度。
 * 通过 stellar.consistency.scheduler-enabled 控制开关（测试环境关闭，避免干扰用例）。
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class ConsistencyTaskScheduler {

    private static final int BATCH_SIZE = 50;

    private final ConsistencyTaskProcessor consistencyTaskProcessor;
    private final AtomicBoolean running = new AtomicBoolean(false);

    @Value("${stellar.consistency.scheduler-enabled:true}")
    private boolean schedulerEnabled = true;

    @Value("${stellar.consistency.batch-size:50}")
    private int batchSize = BATCH_SIZE;

    @Scheduled(fixedDelayString = "${stellar.consistency.interval-ms:30000}",
            initialDelayString = "${stellar.consistency.initial-delay-ms:20000}")
    public void processConsistencyTasks() {
        if (!schedulerEnabled) {
            return;
        }
        if (!running.compareAndSet(false, true)) {
            return;
        }
        try {
            int processed = consistencyTaskProcessor.processDue(batchSize <= 0 ? BATCH_SIZE : batchSize);
            if (processed > 0) {
                log.info("[ConsistencyTask] 本轮处理补偿任务数: {}", processed);
            }
        } catch (Exception e) {
            log.error("[ConsistencyTask] 定时补偿任务调度异常", e);
        } finally {
            running.set(false);
        }
    }
}
