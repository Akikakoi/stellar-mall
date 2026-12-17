package com.stellar.service;

import com.stellar.consistency.ConsistencyTaskType;
import com.stellar.result.PageResult;

import java.util.Map;

public interface ConsistencyTaskService {

    /**
     * 写入补偿任务（幂等：同一 bizKey 已存在时直接返回已有任务 id）。
     * 默认加入当前事务：与业务主操作同提交/同回滚。
     */
    Long enqueue(ConsistencyTaskType type, String bizKey, String bizId, Map<String, Object> payload);

    /**
     * 独立事务写入补偿任务。用于事务完成回调（afterCompletion）等已不在主事务内的补偿场景。
     */
    Long enqueueInNewTransaction(ConsistencyTaskType type, String bizKey, String bizId, Map<String, Object> payload);

    PageResult pageTasks(int page, int pageSize, Integer status, String taskType, String bizId);

    Map<String, Long> stats();
}
