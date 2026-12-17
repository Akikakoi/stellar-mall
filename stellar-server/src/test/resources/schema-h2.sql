DROP TABLE IF EXISTS stellar_category;
CREATE TABLE stellar_category (
    id            BIGINT   NOT NULL AUTO_INCREMENT, name VARCHAR(32) NOT NULL,
    type          TINYINT  NOT NULL DEFAULT 1,      sort INT NOT NULL DEFAULT 0,
    status        TINYINT  NOT NULL DEFAULT 1,      create_time DATETIME NOT NULL,
    create_user   BIGINT   NOT NULL,                update_time DATETIME NOT NULL,
    update_user   BIGINT   NOT NULL,
    PRIMARY KEY (id), CONSTRAINT uk_name_type UNIQUE (name, type)
);

DROP TABLE IF EXISTS stellar_employee;
CREATE TABLE stellar_employee (
    id            BIGINT   NOT NULL AUTO_INCREMENT,  name VARCHAR(32) NOT NULL,
    username      VARCHAR(32) NOT NULL,              password VARCHAR(64) NOT NULL,
    phone         VARCHAR(11),                       sex VARCHAR(2),
    id_number     VARCHAR(18),                       role VARCHAR(32) NOT NULL DEFAULT 'employee',
    status        TINYINT  NOT NULL DEFAULT 1,       create_time DATETIME NOT NULL,
    create_user   BIGINT   NOT NULL,                 update_time DATETIME NOT NULL,
    update_user   BIGINT   NOT NULL,
    PRIMARY KEY (id), CONSTRAINT uk_username UNIQUE (username)
);

DROP TABLE IF EXISTS stellar_user;
CREATE TABLE stellar_user (
    id            BIGINT   NOT NULL AUTO_INCREMENT,  email VARCHAR(64) NOT NULL,
    password      VARCHAR(64) NOT NULL,              nickname VARCHAR(32),
    avatar VARCHAR(255),
    role          VARCHAR(32) DEFAULT 'user',        status TINYINT NOT NULL DEFAULT 1,
    create_time   DATETIME NOT NULL,                 create_user BIGINT NOT NULL DEFAULT 0,
    update_time   DATETIME NOT NULL,                 update_user BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (id), CONSTRAINT uk_email UNIQUE (email)
);

DROP TABLE IF EXISTS stellar_address_book;
CREATE TABLE stellar_address_book (
    id            BIGINT   NOT NULL AUTO_INCREMENT,  user_id BIGINT NOT NULL,
    consignee     VARCHAR(32) NOT NULL,              phone VARCHAR(20) NOT NULL,
    province      VARCHAR(32),                       city VARCHAR(32),
    district      VARCHAR(32),                       detail VARCHAR(200),
    is_default    TINYINT  DEFAULT 0,                create_time DATETIME NOT NULL,
    create_user   BIGINT   NOT NULL,                 update_time DATETIME NOT NULL,
    update_user   BIGINT   NOT NULL,                 PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_spu;
CREATE TABLE stellar_spu (
    id BIGINT NOT NULL AUTO_INCREMENT, name VARCHAR(100) NOT NULL,
    sub_title VARCHAR(200), brand_id BIGINT, category_id BIGINT, category2_id BIGINT,
    description CLOB, description_md CLOB, main_image VARCHAR(500),
    sub_images CLOB,
    sale_count INT DEFAULT 0, comment_count INT DEFAULT 0,
    total_stock INT DEFAULT 0, sku_count INT DEFAULT 0,
    min_price DECIMAL(10,2) DEFAULT 0, max_price DECIMAL(10,2) DEFAULT 0,
    is_new TINYINT DEFAULT 0, is_hot TINYINT DEFAULT 0,
    sort INT DEFAULT 0, status TINYINT NOT NULL DEFAULT 1,
    per_user_limit INT NOT NULL DEFAULT 0,
    on_shelf_time DATETIME, off_shelf_time DATETIME,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL, PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_service_item;
CREATE TABLE stellar_service_item (
    id BIGINT NOT NULL AUTO_INCREMENT,
    code VARCHAR(64) NOT NULL,
    title VARCHAR(128) NOT NULL,
    price DECIMAL(10,2) NOT NULL DEFAULT 0,
    description VARCHAR(255),
    status TINYINT NOT NULL DEFAULT 1,
    create_time DATETIME NOT NULL,
    update_time DATETIME NOT NULL, PRIMARY KEY (id),
    CONSTRAINT uk_service_code UNIQUE (code)
);

DROP TABLE IF EXISTS stellar_spu_service;
CREATE TABLE stellar_spu_service (
    id BIGINT NOT NULL AUTO_INCREMENT,
    spu_id BIGINT NOT NULL,
    service_id BIGINT NOT NULL, PRIMARY KEY (id),
    CONSTRAINT uk_spu_service UNIQUE (spu_id, service_id)
);

DROP TABLE IF EXISTS stellar_sku;
CREATE TABLE stellar_sku (
    id BIGINT NOT NULL AUTO_INCREMENT, spu_id BIGINT NOT NULL,
    name VARCHAR(200) NOT NULL, specs VARCHAR(500), specs_json VARCHAR(1000),
    price DECIMAL(10,2) NOT NULL DEFAULT 0, original_price DECIMAL(10,2) DEFAULT 0,
    cost_price DECIMAL(10,2) DEFAULT 0,
    stock INT DEFAULT 0, warn_stock INT DEFAULT 10, version INT DEFAULT 0,
    weight_g INT DEFAULT 0, barcode VARCHAR(64),
    image VARCHAR(500), sort INT DEFAULT 0,
    status TINYINT NOT NULL DEFAULT 1,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL, PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_stock_log;
CREATE TABLE stellar_stock_log (
    id BIGINT NOT NULL AUTO_INCREMENT, sku_id BIGINT NOT NULL,
    type TINYINT NOT NULL, quantity INT NOT NULL,
    stock_before INT NOT NULL, stock_after INT NOT NULL,
    remark VARCHAR(255), business_type VARCHAR(32), business_no VARCHAR(64),
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL, PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_mall_order;
CREATE TABLE stellar_mall_order (
    id BIGINT NOT NULL AUTO_INCREMENT, order_no VARCHAR(64) NOT NULL,
    user_id BIGINT NOT NULL, address_id BIGINT,
    total_amount DECIMAL(10,2) NOT NULL DEFAULT 0, pay_amount DECIMAL(10,2) NOT NULL DEFAULT 0,
    pay_method TINYINT, status VARCHAR(16) NOT NULL DEFAULT 'PENDING',
    address VARCHAR(500), consignee VARCHAR(50) NOT NULL DEFAULT '', phone VARCHAR(20) NOT NULL DEFAULT '',
    cancel_reason VARCHAR(500), pay_time DATETIME,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL,
    PRIMARY KEY (id), CONSTRAINT uk_order_no UNIQUE (order_no)
);

DROP TABLE IF EXISTS stellar_mall_order_item;
CREATE TABLE stellar_mall_order_item (
    id BIGINT NOT NULL AUTO_INCREMENT, order_id BIGINT NOT NULL,
    spu_id BIGINT NOT NULL, sku_id BIGINT NOT NULL,
    spu_name VARCHAR(255) NOT NULL, sku_specs VARCHAR(500) DEFAULT NULL,
    price DECIMAL(10,2) NOT NULL, qty INT NOT NULL,
    subtotal DECIMAL(10,2) NOT NULL,
    extra_amount DECIMAL(12,2) DEFAULT NULL,
    service_info VARCHAR(1000) DEFAULT NULL,
    PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_cart;
CREATE TABLE stellar_cart (
    id BIGINT NOT NULL AUTO_INCREMENT, user_id BIGINT NOT NULL,
    spu_id BIGINT NOT NULL, sku_id BIGINT NOT NULL,
    quantity INT NOT NULL DEFAULT 1, checked TINYINT DEFAULT 1,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL, PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_rag_sync_outbox;
CREATE TABLE stellar_rag_sync_outbox (
    id BIGINT NOT NULL AUTO_INCREMENT, biz_type VARCHAR(16) NOT NULL,
    biz_id BIGINT NOT NULL, op_type VARCHAR(32) NOT NULL DEFAULT 'SAVE',
    synced TINYINT NOT NULL DEFAULT 0, failed TINYINT NOT NULL DEFAULT 0,
    retry_count INT NOT NULL DEFAULT 0, max_attempt INT NOT NULL DEFAULT 3,
    last_try_time DATETIME, last_error_msg VARCHAR(1000),
    locked_until DATETIME, next_retry_time DATETIME,
    payload_json CLOB,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL, PRIMARY KEY (id)
);

-- ============================================================
-- 优惠券：取消订单链路要「退还优惠券」（CouponService.returnCouponByOrderId）
-- 列名/类型对齐生产：stellar_mall_ddl.sql 的 stellar_coupon / stellar_user_coupon
-- ============================================================
DROP TABLE IF EXISTS stellar_coupon;
CREATE TABLE stellar_coupon (
    id BIGINT NOT NULL AUTO_INCREMENT, name VARCHAR(100) NOT NULL,
    type TINYINT NOT NULL DEFAULT 1,
    condition_amount DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    discount_amount DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    total_count INT NOT NULL, received_count INT NOT NULL DEFAULT 0,
    used_count INT NOT NULL DEFAULT 0, per_user_limit INT NOT NULL DEFAULT 1,
    start_time DATETIME NOT NULL, end_time DATETIME NOT NULL,
    status TINYINT NOT NULL DEFAULT 1,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL DEFAULT 0,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_user_coupon;
CREATE TABLE stellar_user_coupon (
    id BIGINT NOT NULL AUTO_INCREMENT, user_id BIGINT NOT NULL, coupon_id BIGINT NOT NULL,
    status TINYINT NOT NULL DEFAULT 1, order_id BIGINT DEFAULT NULL, used_time DATETIME DEFAULT NULL,
    create_time DATETIME NOT NULL, create_user BIGINT NOT NULL DEFAULT 0,
    update_time DATETIME NOT NULL, update_user BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (id)
);

-- ============================================================
-- 积分：取消订单链路要「解冻积分」（PointsService.unfreezePointsForOrder）
-- 列名/类型对齐生产：V11__points_system.sql / V12__points_payment.sql
-- ============================================================
DROP TABLE IF EXISTS stellar_user_points;
CREATE TABLE stellar_user_points (
    id BIGINT NOT NULL AUTO_INCREMENT, user_id BIGINT NOT NULL,
    total_points INT NOT NULL DEFAULT 0, available_points INT NOT NULL DEFAULT 0,
    frozen_points INT NOT NULL DEFAULT 0, total_earned INT NOT NULL DEFAULT 0,
    total_spent INT NOT NULL DEFAULT 0, version INT NOT NULL DEFAULT 0,
    create_time DATETIME NOT NULL, update_time DATETIME NOT NULL,
    PRIMARY KEY (id), CONSTRAINT uk_user_points_user UNIQUE (user_id)
);

DROP TABLE IF EXISTS stellar_points_payment;
CREATE TABLE stellar_points_payment (
    id BIGINT NOT NULL AUTO_INCREMENT, order_id BIGINT NOT NULL, user_id BIGINT NOT NULL,
    points INT NOT NULL, amount DECIMAL(10,2) NOT NULL DEFAULT 0.00,
    type TINYINT NOT NULL, biz_desc VARCHAR(200) DEFAULT NULL,
    create_time DATETIME NOT NULL, PRIMARY KEY (id)
);

-- ============================================================
-- 通知与用户消息：发货/收货/券到期通知要写这两张表
-- 列名/类型对齐生产：V8__notification.sql 的 stellar_notification_log、
-- stellar_mall_ddl.sql 的 stellar_user_message
-- ============================================================
DROP TABLE IF EXISTS stellar_notification_log;
CREATE TABLE stellar_notification_log (
    id BIGINT NOT NULL AUTO_INCREMENT, user_id BIGINT,
    phone VARCHAR(20), email VARCHAR(100),
    channel VARCHAR(20) NOT NULL DEFAULT 'SMS', type VARCHAR(30) NOT NULL,
    title VARCHAR(200), content CLOB NOT NULL,
    status TINYINT NOT NULL DEFAULT 0, error_msg VARCHAR(500),
    send_time DATETIME, create_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
);

DROP TABLE IF EXISTS stellar_user_message;
CREATE TABLE stellar_user_message (
    id BIGINT NOT NULL AUTO_INCREMENT, user_id BIGINT NOT NULL,
    type VARCHAR(32) NOT NULL, title VARCHAR(200) NOT NULL,
    content VARCHAR(1000) DEFAULT '', ref_id BIGINT DEFAULT NULL,
    is_read TINYINT NOT NULL DEFAULT 0, create_time DATETIME NOT NULL,
    PRIMARY KEY (id)
);

-- ============================================================
-- 最终一致性补偿任务 / 销量幂等台账 / 积分流水
-- ============================================================
DROP TABLE IF EXISTS stellar_consistency_task;
CREATE TABLE stellar_consistency_task (
    id BIGINT NOT NULL AUTO_INCREMENT,
    task_type VARCHAR(32) NOT NULL,
    biz_key VARCHAR(128) NOT NULL,
    biz_id VARCHAR(64) DEFAULT NULL,
    payload_json VARCHAR(2000) NOT NULL DEFAULT '{}',
    status TINYINT NOT NULL DEFAULT 0,
    retry_count INT NOT NULL DEFAULT 0,
    max_attempt INT NOT NULL DEFAULT 5,
    next_retry_time DATETIME NOT NULL,
    last_try_time DATETIME DEFAULT NULL,
    last_error_msg VARCHAR(1000) DEFAULT NULL,
    create_time DATETIME NOT NULL,
    update_time DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uk_consistency_biz_key UNIQUE (biz_key)
);

DROP TABLE IF EXISTS stellar_sales_ledger;
CREATE TABLE stellar_sales_ledger (
    id BIGINT NOT NULL AUTO_INCREMENT,
    biz_key VARCHAR(128) NOT NULL,
    op_type VARCHAR(16) NOT NULL,
    order_id BIGINT NOT NULL,
    spu_id BIGINT NOT NULL,
    qty INT NOT NULL,
    create_time DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uk_sales_ledger_biz_key UNIQUE (biz_key)
);

DROP TABLE IF EXISTS stellar_points_record;
CREATE TABLE stellar_points_record (
    id BIGINT NOT NULL AUTO_INCREMENT,
    user_id BIGINT NOT NULL,
    type TINYINT NOT NULL,
    points INT NOT NULL,
    balance_after INT NOT NULL,
    biz_type VARCHAR(50) NOT NULL,
    biz_id VARCHAR(100) DEFAULT NULL,
    description VARCHAR(200) DEFAULT NULL,
    expired_time DATE DEFAULT NULL,
    create_time DATETIME NOT NULL,
    PRIMARY KEY (id)
);
