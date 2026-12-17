package com.stellar.ragsync;

import com.stellar.exception.BaseException;
import com.stellar.properties.ChatBiProperties;
import com.stellar.ragsync.client.RagSyncClient;
import com.stellar.service.impl.ChatBiServiceImpl;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import javax.sql.DataSource;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * ChatBI SQL 安全校验测试：AST 级表白名单 + 敏感列/通配列拦截 + 单条 SELECT 限制。
 */
@ExtendWith(MockitoExtension.class)
@DisplayName("ChatBI SQL 安全校验 — validateAndSanitize")
class ChatBiSqlValidationTest {

    @Mock private RagSyncClient ragSyncClient;
    @Mock private DataSource dataSource;

    // 通过反射调用 package-private 方法，避免依赖 Spring 容器；异常解包为原始 RuntimeException
    private String sanitize(String sql) {
        try {
            var method = ChatBiServiceImpl.class.getDeclaredMethod("validateAndSanitize", String.class);
            method.setAccessible(true);
            ChatBiServiceImpl service = new ChatBiServiceImpl(ragSyncClient, dataSource, new ChatBiProperties());
            return (String) method.invoke(service, sql);
        } catch (java.lang.reflect.InvocationTargetException e) {
            Throwable cause = e.getCause();
            if (cause instanceof RuntimeException re) throw re;
            throw new RuntimeException(cause);
        } catch (ReflectiveOperationException e) {
            throw new RuntimeException(e);
        }
    }

    private void assertRejected(String sql, String expectedFragment) {
        BaseException ex = assertThrows(BaseException.class, () -> sanitize(sql), "应拒绝: " + sql);
        if (expectedFragment != null) {
            assertTrue(ex.getMessage().contains(expectedFragment),
                    "拒绝原因应包含「" + expectedFragment + "」，实际: " + ex.getMessage());
        }
    }

    @Test @DisplayName("正常统计 SQL 放行并自动补 LIMIT")
    void normalSelect_passAndAppendLimit() {
        String result = sanitize("SELECT COUNT(*) FROM stellar_mall_order");
        assertTrue(result.contains("LIMIT 100"), "应自动补 LIMIT 100，实际: " + result);
    }

    @Test @DisplayName("查询订单金额等业务列放行（非敏感列）")
    void businessColumns_pass() {
        String result = sanitize(
                "SELECT o.status, COUNT(*) AS cnt, SUM(oi.subtotal) FROM stellar_mall_order o JOIN stellar_mall_order_item oi ON oi.order_id = o.id WHERE o.status = 'PAID'");
        assertNotNull(result);
    }

    @Test @DisplayName("子查询与 UNION 全部为白名单表时放行")
    void allowedSubqueryAndUnion_pass() {
        String sub = sanitize("SELECT COUNT(*) FROM (SELECT id FROM stellar_mall_order) t");
        assertTrue(sub.contains("LIMIT 100"));
        String union = sanitize(
                "SELECT status FROM stellar_mall_order UNION ALL SELECT status FROM stellar_after_sale");
        assertTrue(union.contains("LIMIT 100"));
    }

    @Test @DisplayName("已带顶层 LIMIT 时保留原值不重复追加")
    void existingTopLevelLimit_preserved() {
        String result = sanitize("SELECT id, status FROM stellar_mall_order ORDER BY create_time DESC LIMIT 20");
        assertTrue(result.contains("LIMIT 20"));
        assertFalse(result.contains("LIMIT 20 LIMIT"), "不应重复追加 LIMIT，实际: " + result);
        assertFalse(result.contains("LIMIT 100"), "已有顶层 LIMIT 不应改写，实际: " + result);
    }

    @Test @DisplayName("SELECT 手机号（敏感列）→ 拒绝")
    void selectPhone_rejected() {
        assertRejected("SELECT phone FROM stellar_mall_order", "敏感字段「phone」");
    }

    @Test @DisplayName("SELECT 密码哈希（敏感列）→ 拒绝")
    void selectPasswordHash_rejected() {
        assertRejected("SELECT password_hash FROM stellar_employee", "敏感字段「password_hash」");
    }

    @Test @DisplayName("带表前缀查询敏感列（u.phone）→ 拒绝")
    void selectPrefixedSensitiveColumn_rejected() {
        assertRejected("SELECT u.phone, u.nickname FROM stellar_mall_user u", "敏感字段「phone」");
    }

    @ParameterizedTest(name = "敏感列出现在任意位置均拒绝: {0}")
    @ValueSource(strings = {
            "SELECT nickname FROM stellar_mall_user WHERE email = 'a@b.com'",
            "SELECT COUNT(*) FROM stellar_mall_order GROUP BY address",
            "SELECT `email` FROM stellar_mall_user",
            "SELECT u.`email` FROM stellar_mall_user u",
            "SELECT consignee FROM stellar_mall_order",
            "SELECT address_detail FROM stellar_mall_order"
    })
    @DisplayName("敏感列出现在 WHERE/GROUP BY/反引号包裹等位置 → 拒绝")
    void sensitiveColumnAnywhere_rejected(String sql) {
        assertRejected(sql, "敏感字段");
    }

    @Test @DisplayName("SELECT * 通配 → 拒绝")
    void selectStar_rejected() {
        assertRejected("SELECT * FROM stellar_mall_order", "SELECT *");
    }

    @Test @DisplayName("表别名通配（o.*）→ 拒绝")
    void selectQualifiedStar_rejected() {
        assertRejected("SELECT o.* FROM stellar_mall_order o", "通配列");
    }

    @Test @DisplayName("子查询内 SELECT * → 拒绝")
    void selectStarInSubquery_rejected() {
        assertRejected("SELECT COUNT(*) FROM (SELECT * FROM stellar_mall_order) t", "SELECT *");
    }

    @Test @DisplayName("非 SELECT 语句 → 拒绝")
    void nonSelect_rejected() {
        assertRejected("DELETE FROM stellar_mall_order", "不是单条 SELECT");
        assertRejected("SHOW TABLES", "不是单条 SELECT");
        assertRejected("UPDATE stellar_mall_order SET status = 'X'", "不是单条 SELECT");
    }

    @Test @DisplayName("多语句（含分号）→ 拒绝")
    void multiStatement_rejected() {
        assertRejected("SELECT COUNT(*) FROM stellar_spu; DROP TABLE stellar_spu", "多条语句");
    }

    @Test @DisplayName("未授权表 → 拒绝")
    void unauthorizedTable_rejected() {
        assertRejected("SELECT COUNT(*) FROM stellar_employee", "未授权的表「stellar_employee」");
    }

    @Test @DisplayName("逗号隐式 JOIN 混入未授权表 → 拒绝（旧 FROM/JOIN 正则绕过点）")
    void commaJoinUnauthorizedTable_rejected() {
        assertRejected("SELECT o.id FROM stellar_mall_order o, stellar_employee e WHERE e.id = o.user_id",
                "未授权的表「stellar_employee」");
    }

    @Test @DisplayName("反引号包裹未授权表 → 拒绝（旧正则绕过点）")
    void backtickTable_rejected() {
        assertRejected("SELECT COUNT(*) FROM `stellar_employee`", "未授权的表「stellar_employee」");
    }

    @Test @DisplayName("库名限定表 → 拒绝")
    void schemaQualifiedTable_rejected() {
        assertRejected("SELECT COUNT(*) FROM stellar_mall.stellar_mall_order", "未授权的表");
        assertRejected("SELECT COUNT(*) FROM mysql.user", "未授权的表");
    }

    @Test @DisplayName("CTE（WITH）→ 拒绝")
    void cte_rejected() {
        assertRejected("WITH x AS (SELECT id FROM stellar_mall_order) SELECT COUNT(*) FROM x", "CTE");
    }

    @Test @DisplayName("子查询内未授权表 → 拒绝")
    void subqueryUnauthorizedTable_rejected() {
        assertRejected("SELECT COUNT(*) FROM stellar_mall_order WHERE user_id IN (SELECT id FROM stellar_employee)",
                "未授权的表「stellar_employee」");
    }

    @Test @DisplayName("UNION 分支未授权表 → 拒绝")
    void unionUnauthorizedTable_rejected() {
        assertRejected("SELECT id FROM stellar_mall_order UNION ALL SELECT id FROM stellar_employee",
                "未授权的表「stellar_employee」");
    }

    @Test @DisplayName("危险函数 sleep/benchmark/load_file → 拒绝")
    void dangerousFunction_rejected() {
        assertRejected("SELECT SLEEP(5) FROM stellar_mall_order", "禁止的函数「sleep」");
        assertRejected("SELECT BENCHMARK(1000000, MD5('a')) FROM stellar_mall_order", "禁止的函数「benchmark」");
        assertRejected("SELECT LOAD_FILE('/etc/passwd') FROM stellar_mall_order", "禁止的函数「load_file」");
        assertRejected("SELECT GET_LOCK('x', 10) FROM stellar_mall_order", "禁止的函数「get_lock」");
    }

    @Test @DisplayName("MySQL 可执行注释 → 拒绝")
    void executableComment_rejected() {
        assertRejected("SELECT /*!50000 SLEEP(5) */ COUNT(*) FROM stellar_mall_order", "可执行注释");
    }

    @Test @DisplayName("INTO OUTFILE / FOR UPDATE / LOCK IN SHARE MODE / PROCEDURE 加锁读 → 拒绝")
    void intoAndLockingRead_rejected() {
        assertRejected("SELECT id FROM stellar_mall_order INTO OUTFILE '/tmp/x'", "INTO");
        assertRejected("SELECT id FROM stellar_mall_order FOR UPDATE", "加锁读");
        assertRejected("SELECT id FROM stellar_mall_order LOCK IN SHARE MODE", "加锁读");
        assertRejected("SELECT id FROM stellar_mall_order PROCEDURE ANALYSE()", null);
    }

    @Test @DisplayName("语法无法解析 → 拒绝")
    void unparsableSql_rejected() {
        assertRejected("SELECT FROM WHERE", "无法解析");
        assertRejected("", "未生成有效 SQL");
    }

    @Test @DisplayName("结尾单个分号容忍并去除")
    void trailingSemicolon_stripped() {
        String result = sanitize("SELECT COUNT(*) FROM stellar_mall_order;");
        assertEquals("SELECT COUNT(*) FROM stellar_mall_order LIMIT 100", result);
    }
}
