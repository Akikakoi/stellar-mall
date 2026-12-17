package com.stellar.consistency;

/**
 * 最终一致性补偿任务类型。
 */
public enum ConsistencyTaskType {
    POINTS_EARN,
    POINTS_CONSUME,
    POINTS_UNFREEZE,
    POINTS_RECLAIM,
    POINTS_REFUND,
    SALES_INCR,
    SALES_DECR;

    public static ConsistencyTaskType from(String value) {
        if (value == null) {
            throw new IllegalArgumentException("任务类型为空");
        }
        try {
            return ConsistencyTaskType.valueOf(value.trim().toUpperCase());
        } catch (IllegalArgumentException e) {
            throw new IllegalArgumentException("未知任务类型: " + value);
        }
    }
}
