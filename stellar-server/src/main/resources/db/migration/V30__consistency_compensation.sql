-- ============================================================
-- V30: 最终一致性补偿任务表 + 销量幂等台账 + RAG Outbox 租约/退避列
-- 说明：
--  1) stellar_consistency_task 承载积分/销量等辅助副作用失败后的持久化补偿与指数退避重试；
--  2) stellar_sales_ledger 以唯一 biz_key 保证销量累加/回减重试 exactly-once；
--  3) outbox 新增 locked_until / next_retry_time 支撑多实例抢占、租约回收与失败退避。
-- 全部 DDL 幂等：表使用 IF NOT EXISTS，加列/加索引先查 information_schema。
-- ============================================================

CREATE TABLE IF NOT EXISTS stellar_consistency_task (
    id              BIGINT        NOT NULL AUTO_INCREMENT COMMENT '主键',
    task_type       VARCHAR(32)   NOT NULL                COMMENT '任务类型：POINTS_EARN/POINTS_CONSUME/POINTS_UNFREEZE/POINTS_RECLAIM/POINTS_REFUND/SALES_INCR/SALES_DECR',
    biz_key         VARCHAR(128)  NOT NULL                COMMENT '业务幂等键（唯一）',
    biz_id          VARCHAR(64)   DEFAULT NULL            COMMENT '业务主键（订单 id 等，用于管理端过滤）',
    payload_json    VARCHAR(2000) NOT NULL DEFAULT '{}'   COMMENT '任务参数 JSON',
    status          TINYINT       NOT NULL DEFAULT 0      COMMENT '状态：0 待处理 1 处理中 2 成功 3 已达最大重试（人工介入）',
    retry_count     INT           NOT NULL DEFAULT 0      COMMENT '已尝试次数',
    max_attempt     INT           NOT NULL DEFAULT 5      COMMENT '最大尝试次数',
    next_retry_time DATETIME      NOT NULL                COMMENT '下次可执行时间',
    last_try_time   DATETIME      DEFAULT NULL            COMMENT '最后一次尝试时间',
    last_error_msg  VARCHAR(1000) DEFAULT NULL            COMMENT '最后一次失败信息',
    create_time     DATETIME      NOT NULL                COMMENT '创建时间',
    update_time     DATETIME      NOT NULL                COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_consistency_biz_key (biz_key),
    KEY idx_consistency_due (status, next_retry_time),
    KEY idx_consistency_type_biz (task_type, biz_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='最终一致性补偿任务表';

CREATE TABLE IF NOT EXISTS stellar_sales_ledger (
    id          BIGINT       NOT NULL AUTO_INCREMENT COMMENT '主键',
    biz_key     VARCHAR(128) NOT NULL                COMMENT '幂等键：INCR:{orderId}:{itemId}:{spuId} / DECR:{orderId}:{itemId}:{skuId}:{spuId}',
    op_type     VARCHAR(16)  NOT NULL                COMMENT '操作类型：INCR / DECR',
    order_id    BIGINT       NOT NULL                COMMENT '订单 id',
    spu_id      BIGINT       NOT NULL                COMMENT 'SPU id',
    qty         INT          NOT NULL                COMMENT '变动数量',
    create_time DATETIME     NOT NULL                COMMENT '创建时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_sales_ledger_biz_key (biz_key),
    KEY idx_sales_ledger_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci COMMENT='销量变动幂等台账';

-- ---------- stellar_rag_sync_outbox 加列（幂等） ----------
SET @outbox_exists := (
    SELECT COUNT(*) FROM information_schema.tables
    WHERE table_schema = DATABASE()
      AND table_name = 'stellar_rag_sync_outbox'
);

SET @locked_until_exists := (
    SELECT COUNT(*) FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'stellar_rag_sync_outbox'
      AND column_name = 'locked_until'
);
SET @ddl := IF(
    @outbox_exists = 0,
    'SELECT 1',
    IF(
        @locked_until_exists = 0,
        'ALTER TABLE stellar_rag_sync_outbox ADD COLUMN locked_until DATETIME DEFAULT NULL COMMENT ''处理租约到期时间''',
        'SELECT 1'
    )
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @next_retry_time_exists := (
    SELECT COUNT(*) FROM information_schema.columns
    WHERE table_schema = DATABASE()
      AND table_name = 'stellar_rag_sync_outbox'
      AND column_name = 'next_retry_time'
);
SET @ddl := IF(
    @outbox_exists = 0,
    'SELECT 1',
    IF(
        @next_retry_time_exists = 0,
        'ALTER TABLE stellar_rag_sync_outbox ADD COLUMN next_retry_time DATETIME DEFAULT NULL COMMENT ''下次可处理时间（失败退避）''',
        'SELECT 1'
    )
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @outbox_due_idx_exists := (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE()
      AND table_name = 'stellar_rag_sync_outbox'
      AND index_name = 'idx_outbox_due'
);
SET @ddl := IF(
    @outbox_exists = 0,
    'SELECT 1',
    IF(
        @outbox_due_idx_exists = 0,
        'ALTER TABLE stellar_rag_sync_outbox ADD INDEX idx_outbox_due (synced, failed, next_retry_time, locked_until)',
        'SELECT 1'
    )
);
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
