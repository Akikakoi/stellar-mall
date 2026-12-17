-- =========================================================================
-- 星耀商城 stellar-mall —— ChatBI 专用只读账号（增量脚本，已有库直接执行）
-- 账号：stellar_chatbi（默认密码 123456，生产环境务必改成强随机密码）
-- 权限：仅 8 张 ChatBI 统计白名单表的 SELECT，不能读写其余 30+ 张表
-- 说明：新库初始化可直接执行 stellar_mall_accounts.sql（已包含本账号）
-- 执行：mysql -uroot -p < stellar_chatbi_readonly.sql
-- =========================================================================

-- ⚠️ 若账号已存在且需改密码，先执行（替换为强密码）：
--   ALTER USER 'stellar_chatbi'@'%' IDENTIFIED BY '<强密码>';
CREATE USER IF NOT EXISTS 'stellar_chatbi'@'%' IDENTIFIED BY '123456';
CREATE USER IF NOT EXISTS 'stellar_chatbi'@'localhost' IDENTIFIED BY '123456';
CREATE USER IF NOT EXISTS 'stellar_chatbi'@'127.0.0.1' IDENTIFIED BY '123456';

-- 只授予 ChatBI 允许查询的 8 张表，不授予任何写权限 / 其他表权限
GRANT SELECT ON stellar_mall.stellar_mall_order      TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_mall_order_item TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_spu             TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_sku             TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_category        TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_mall_user       TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_after_sale      TO 'stellar_chatbi'@'%';
GRANT SELECT ON stellar_mall.stellar_coupon          TO 'stellar_chatbi'@'%';

GRANT SELECT ON stellar_mall.stellar_mall_order      TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_mall_order_item TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_spu             TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_sku             TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_category        TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_mall_user       TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_after_sale      TO 'stellar_chatbi'@'localhost';
GRANT SELECT ON stellar_mall.stellar_coupon          TO 'stellar_chatbi'@'localhost';

GRANT SELECT ON stellar_mall.stellar_mall_order      TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_mall_order_item TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_spu             TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_sku             TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_category        TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_mall_user       TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_after_sale      TO 'stellar_chatbi'@'127.0.0.1';
GRANT SELECT ON stellar_mall.stellar_coupon          TO 'stellar_chatbi'@'127.0.0.1';

FLUSH PRIVILEGES;

-- =========================================================================
-- 验证（root 登录后执行）：
--   SHOW GRANTS FOR 'stellar_chatbi'@'%';
--     → 应只看到 8 条 GRANT SELECT ON `stellar_mall`.`stellar_*` 及 USAGE
--   mysql -ustellar_chatbi -p123456 -D stellar_mall -e "SELECT COUNT(*) FROM stellar_mall_order;"
--     → 成功
--   mysql -ustellar_chatbi -p123456 -D stellar_mall -e "SELECT COUNT(*) FROM stellar_employee;"
--     → 应报错 SELECT command denied（该表不在白名单）
--   mysql -ustellar_chatbi -p123456 -D stellar_mall -e "DELETE FROM stellar_mall_order LIMIT 1;"
--     → 应报错 DELETE command denied
-- =========================================================================
