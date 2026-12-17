package com.stellar.entity;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.io.Serializable;
import java.time.LocalDateTime;

/**
 * 最终一致性补偿任务（stellar_consistency_task）。
 * 积分/销量等辅助副作用失败时，与业务主事务一起落一条待补偿任务，
 * 由后台处理器按指数退避重试，超过最大次数进入 DEAD 状态等待人工处理。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class ConsistencyTask implements Serializable {

    public static final int STATUS_PENDING = 0;
    public static final int STATUS_PROCESSING = 1;
    public static final int STATUS_SUCCESS = 2;
    public static final int STATUS_DEAD = 3;

    private Long id;

    /** 任务类型：POINTS_EARN / POINTS_CONSUME / POINTS_UNFREEZE / POINTS_RECLAIM / POINTS_REFUND / SALES_INCR / SALES_DECR */
    private String taskType;

    /** 业务幂等键（唯一） */
    private String bizKey;

    /** 业务标识（通常为 orderId，便于排查/过滤） */
    private String bizId;

    /** 补偿参数 JSON */
    private String payloadJson;

    /** 0 待处理 / 1 处理中 / 2 成功 / 3 已达最大尝试次数 */
    private Integer status;

    /** 已尝试次数 */
    private Integer retryCount;

    /** 最大尝试次数 */
    private Integer maxAttempt;

    /** 下次可执行时间（指数退避） */
    private LocalDateTime nextRetryTime;

    /** 最后一次尝试时间（同时作为处理租约起点） */
    private LocalDateTime lastTryTime;

    /** 最后一次失败摘要 */
    private String lastErrorMsg;

    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
