package com.stellar.service.impl;

import com.alibaba.druid.pool.DruidDataSource;
import com.stellar.exception.BaseException;
import com.stellar.properties.ChatBiProperties;
import com.stellar.ragsync.client.RagSyncClient;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import javax.sql.DataSource;
import java.lang.reflect.Field;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

/**
 * ChatBI 执行链路测试：只读数据源隔离、回退告警路径、错误信息脱敏。
 */
@ExtendWith(MockitoExtension.class)
@DisplayName("ChatBI 执行数据源与错误处理")
class ChatBiServiceReadonlyDataSourceTest {

    @Mock private RagSyncClient ragSyncClient;
    @Mock private DataSource primaryDataSource;

    private Map<String, Object> plan(String sql) {
        Map<String, Object> plan = new LinkedHashMap<>();
        plan.put("sql", sql);
        plan.put("title", "订单总数");
        plan.put("chart_type", "stat");
        plan.put("x_field", "");
        plan.put("y_field", "cnt");
        return plan;
    }

    private String initH2(String dbName) throws Exception {
        String url = "jdbc:h2:mem:" + dbName + ";MODE=MySQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1";
        try (Connection conn = DriverManager.getConnection(url, "sa", "");
             Statement st = conn.createStatement()) {
            st.execute("CREATE TABLE stellar_mall_order (id BIGINT PRIMARY KEY, status VARCHAR(32))");
            st.execute("INSERT INTO stellar_mall_order (id, status) VALUES (1, 'PAID'), (2, 'COMPLETED')");
        }
        return url;
    }

    private ChatBiProperties readonlyProps(String url) {
        ChatBiProperties props = new ChatBiProperties();
        props.setReadonlyUrl(url);
        props.setReadonlyUsername("sa");
        props.setReadonlyPassword("");
        props.setReadonlyDriverClassName("org.h2.Driver");
        return props;
    }

    @Test
    @DisplayName("配置只读数据源时查询走独立连接池，主数据源零访问，销毁时关闭")
    @SuppressWarnings("unchecked")
    void readonlyConfigured_usesDedicatedDataSource() throws Exception {
        String url = initH2("chatbi_ro_use");
        when(ragSyncClient.chatBiGenerateSql(anyMap()))
                .thenReturn(plan("SELECT COUNT(*) AS cnt FROM stellar_mall_order"));
        when(ragSyncClient.chatBiSummary(anyMap())).thenReturn("共 2 笔订单");

        ChatBiServiceImpl service = new ChatBiServiceImpl(ragSyncClient, primaryDataSource, readonlyProps(url));
        Map<String, Object> result = service.query("订单总数是多少");

        List<Map<String, Object>> rows = (List<Map<String, Object>>) result.get("rows");
        assertEquals(1, rows.size());
        assertEquals(2L, ((Number) rows.get(0).values().iterator().next()).longValue());
        assertEquals("共 2 笔订单", result.get("summary"));
        assertEquals("SELECT COUNT(*) AS cnt FROM stellar_mall_order LIMIT 100", result.get("sql"));
        verifyNoInteractions(primaryDataSource);

        Field field = ChatBiServiceImpl.class.getDeclaredField("ownedReadonlyDataSource");
        field.setAccessible(true);
        DruidDataSource owned = (DruidDataSource) field.get(service);
        assertNotNull(owned, "应创建自持有的只读连接池");
        service.closeReadonlyDataSource();
        assertTrue(owned.isClosed(), "销毁时应关闭只读连接池");
    }

    @Test
    @DisplayName("未配置只读数据源时回退主数据源，执行失败不回传底层驱动错误")
    void fallbackToPrimary_sanitizesDatabaseError() throws Exception {
        when(ragSyncClient.chatBiGenerateSql(anyMap()))
                .thenReturn(plan("SELECT COUNT(*) AS cnt FROM stellar_mall_order"));
        when(primaryDataSource.getConnection())
                .thenThrow(new SQLException("secret-db-detail: jdbc:mysql://127.0.0.1 access denied"));

        ChatBiServiceImpl service = new ChatBiServiceImpl(ragSyncClient, primaryDataSource, new ChatBiProperties());
        BaseException ex = assertThrows(BaseException.class, () -> service.query("订单总数"));

        assertEquals("查询执行失败，请换个问法再试", ex.getMessage());
        assertFalse(ex.getMessage().contains("secret-db-detail"));
        verify(primaryDataSource, atLeastOnce()).getConnection();
    }

    @Test
    @DisplayName("SQL 校验不通过时直接拒绝，不触达任何数据源")
    void validationRejected_neverTouchesDataSource() {
        when(ragSyncClient.chatBiGenerateSql(anyMap())).thenReturn(plan("SELECT * FROM stellar_mall_order"));

        ChatBiServiceImpl service = new ChatBiServiceImpl(ragSyncClient, primaryDataSource, new ChatBiProperties());
        BaseException ex = assertThrows(BaseException.class, () -> service.query("所有订单"));

        assertTrue(ex.getMessage().contains("SELECT *"));
        verifyNoInteractions(primaryDataSource);
        verify(ragSyncClient, never()).chatBiSummary(anyMap());
    }

    @Test
    @DisplayName("LLM 返回空计划 / 空问题 → 友好拒绝，不触达数据源")
    void emptyPlanOrQuestion_rejected() {
        when(ragSyncClient.chatBiGenerateSql(anyMap())).thenReturn(null);

        ChatBiServiceImpl service = new ChatBiServiceImpl(ragSyncClient, primaryDataSource, new ChatBiProperties());
        assertEquals("AI 服务返回为空，请稍后重试",
                assertThrows(BaseException.class, () -> service.query("订单总数")).getMessage());
        assertEquals("问题不能为空",
                assertThrows(BaseException.class, () -> service.query("  ")).getMessage());
        verifyNoInteractions(primaryDataSource);
    }
}
