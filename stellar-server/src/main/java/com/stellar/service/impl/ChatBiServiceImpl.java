package com.stellar.service.impl;

import com.alibaba.druid.DbType;
import com.alibaba.druid.pool.DruidDataSource;
import com.alibaba.druid.sql.ast.SQLStatement;
import com.alibaba.druid.sql.ast.expr.SQLAllColumnExpr;
import com.alibaba.druid.sql.ast.expr.SQLIdentifierExpr;
import com.alibaba.druid.sql.ast.expr.SQLMethodInvokeExpr;
import com.alibaba.druid.sql.ast.expr.SQLPropertyExpr;
import com.alibaba.druid.sql.ast.statement.SQLExprTableSource;
import com.alibaba.druid.sql.ast.statement.SQLSelect;
import com.alibaba.druid.sql.ast.statement.SQLSelectItem;
import com.alibaba.druid.sql.ast.statement.SQLSelectQuery;
import com.alibaba.druid.sql.ast.statement.SQLSelectQueryBlock;
import com.alibaba.druid.sql.ast.statement.SQLSelectStatement;
import com.alibaba.druid.sql.dialect.mysql.ast.statement.MySqlSelectQueryBlock;
import com.alibaba.druid.sql.parser.SQLParserUtils;
import com.alibaba.druid.sql.parser.SQLStatementParser;
import com.alibaba.druid.sql.visitor.SQLASTVisitorAdapter;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.stellar.exception.BaseException;
import com.stellar.json.JacksonObjectMapper;
import com.stellar.properties.ChatBiProperties;
import com.stellar.ragsync.client.RagSyncClient;
import com.stellar.service.ChatBiService;
import jakarta.annotation.PreDestroy;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import javax.sql.DataSource;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * AI 智能查数（ChatBI）服务实现。
 * <p>链路：问题 + 表结构 → RAG 端 LLM 生成 SELECT SQL + 图表配置 →
 * 本地基于 Druid AST 做严格白名单校验 → 独立只读数据源执行（限行数/限超时）→
 * 结果回传 RAG 端 LLM 生成自然语言回答。
 * <p>安全设计（纵深防御，LLM 输出一律当作不可信输入）：
 * <ul>
 *   <li>SQL 解析成 AST 后校验：必须单条 SELECT，拒绝分号、多语句、CTE、INTO、加锁读</li>
 *   <li>表名白名单：所有 FROM/JOIN 表（含子查询/UNION 分支）必须在允许列表，拒绝库名限定与反引号绕过</li>
 *   <li>列安全：禁止 {@code SELECT *} / {@code t.*} 通配，任意位置引用敏感列（手机号、邮箱、密码、地址等）直接拒绝</li>
 *   <li>函数黑名单：拒绝 SLEEP / BENCHMARK / LOAD_FILE / GET_LOCK 等耗时段/有副作用函数</li>
 *   <li>数据库层兜底：优先使用专用只读账号（仅 8 张白名单表 SELECT 权限），执行器再限制 maxRows=100、queryTimeout=10s</li>
 * </ul>
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class ChatBiServiceImpl implements ChatBiService {

    private static final ObjectMapper MAPPER = new JacksonObjectMapper();

    /** 允许查询的表（只读统计口径，不含用户敏感字段表） */
    private static final Set<String> ALLOWED_TABLES = new HashSet<>(Arrays.asList(
            "stellar_mall_order", "stellar_mall_order_item", "stellar_spu", "stellar_sku",
            "stellar_category", "stellar_mall_user", "stellar_after_sale", "stellar_coupon"
    ));

    /** 敏感列黑名单：SQL 任意位置（SELECT/WHERE/GROUP BY 等）都不得引用 */
    private static final Set<String> SENSITIVE_COLUMNS = new HashSet<>(Arrays.asList(
            "phone", "password", "password_hash", "id_number", "email", "avatar",
            "access_token", "refresh_token", "token", "secret", "id_card", "address_detail",
            "address", "consignee"
    ));

    /** 禁止调用的函数（耗时/读文件/锁操作） */
    private static final Set<String> FORBIDDEN_FUNCTIONS = new HashSet<>(Arrays.asList(
            "sleep", "benchmark", "load_file", "get_lock", "release_lock", "release_all_locks",
            "is_free_lock", "is_used_lock", "master_pos_wait", "wait_for_executed_gtid_set", "source_pos_wait"
    ));

    /** 单次查询最大返回行数（也是发送给 LLM 做总结的最大行数） */
    private static final int MAX_ROWS = 100;
    private static final int QUERY_TIMEOUT_SECONDS = 10;

    /**
     * 提供给 LLM 的表结构说明（与白名单表一一对应，含统计口径提示）。
     */
    private static final String SCHEMA_DDL = """
            stellar_mall_order 订单表: id, order_no(订单号), user_id, total_amount(订单总额), \
            pay_amount(实付金额), status(状态: PENDING待付款/PAID待发货/SHIPPED待收货/COMPLETED已完成/\
            CANCELLED已取消/REFUNDING退款中/REFUNDED已退款), is_refunded(是否已退款: 0否1是), \
            pay_method(支付方式), create_time(下单时间), pay_time(支付时间)
            stellar_mall_order_item 订单明细表: id, order_id, spu_id, sku_id, spu_name(商品名), \
            sku_specs(规格), price(成交单价), qty(数量), subtotal(小计金额)
            stellar_spu 商品表(SPU): id, name(商品名), sub_title(副标题), category_id(一级分类id), \
            category2_id(二级分类id), sale_count(销量), min_price(最低价), max_price(最高价), \
            total_stock(总库存), is_new, is_hot, status(1上架0下架), create_time
            stellar_sku 规格表(SKU): id, spu_id, name(规格名), specs(规格值), price(售价), \
            original_price(原价), stock(库存), warn_stock(库存预警值), status(1启用0停用)
            stellar_category 分类表: id, name(分类名), type(1一级分类 2二级分类), sort, status
            stellar_mall_user 用户表: id, nickname(昵称), email, status(1正常0禁用), \
            create_time(注册时间)
            stellar_after_sale 售后表: id, order_id, sku_id, user_id, type(1仅退款/2退货退款/3换货), \
            status(1申请中/2商家审核中/3用户退货中/4退款中/5已完成/6已拒绝/7已取消), create_time
            stellar_coupon 优惠券表: id, name, type, condition_amount(使用门槛), \
            discount_amount(优惠金额), total_count(发放总量), received_count(已领取), \
            used_count(已使用), per_user_limit(每人限领), start_time, end_time, status, create_time
            统计口径: 有效销售额（净额） = stellar_mall_order.status IN ('PAID','SHIPPED','COMPLETED','PARTIAL_REFUNDED') \
            AND is_refunded = 0 的 SUM(pay_amount - 已完成售后退款额)。其中已完成售后退款额来自 \
            stellar_after_sale（status=5，按 order_id 汇总 amount）；部分退款订单（PARTIAL_REFUNDED）\
            只扣除已退部分，剩余商品金额仍计入销售额；类目销售额需 stellar_spu 关联 \
            stellar_category（spu.category_id → 一级分类）
            """;

    private final RagSyncClient ragSyncClient;
    private final DataSource dataSource;
    private final ChatBiProperties chatBiProperties;

    /** 只读受限执行器：限行数 + 限超时，与业务 JdbcTemplate 隔离 */
    private volatile JdbcTemplate chatBiJdbc;

    /** 本服务自建的只读连接池（仅当配置了 stellar.chatbi 只读数据源时创建），销毁时关闭 */
    private volatile DruidDataSource ownedReadonlyDataSource;

    @Override
    public Map<String, Object> query(String question) {
        if (question == null || question.trim().isEmpty()) {
            throw new BaseException("问题不能为空");
        }
        question = question.trim();

        // 1. LLM 生成 SQL 计划
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("question", question);
        payload.put("schema_ddl", SCHEMA_DDL);
        Map<String, Object> plan = ragSyncClient.chatBiGenerateSql(payload);
        if (plan == null) {
            throw new BaseException("AI 服务返回为空，请稍后重试");
        }

        String sql = validateAndSanitize(String.valueOf(plan.get("sql")));

        // 2. 执行（限行数/超时）；驱动/数据库错误细节只进日志，不回传前端
        List<Map<String, Object>> rows;
        try {
            rows = chatBiJdbcTemplate().queryForList(sql);
        } catch (Exception e) {
            log.error("[ChatBI] SQL 执行失败: sql={}", sql, e);
            throw new BaseException("查询执行失败，请换个问法再试");
        }

        // 3. LLM 总结回答（结果截断，避免 prompt 过长）
        String resultJson = toJson(rows.size() > MAX_ROWS ? rows.subList(0, MAX_ROWS) : rows);
        Map<String, Object> summaryPayload = new LinkedHashMap<>();
        summaryPayload.put("question", question);
        summaryPayload.put("result_json", resultJson);
        String summary;
        try {
            summary = ragSyncClient.chatBiSummary(summaryPayload);
        } catch (Exception e) {
            // 总结失败不致命，降级为提示语，图表数据照常返回
            log.warn("[ChatBI] 结果总结失败，降级: {}", e.getMessage());
            summary = "（AI 总结生成失败，请直接查看下方图表与数据）";
        }

        // 4. 组装返回
        List<String> columns = new ArrayList<>();
        if (!rows.isEmpty()) {
            rows.get(0).keySet().forEach(k -> columns.add(String.valueOf(k)));
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("question", question);
        result.put("sql", sql);
        result.put("title", String.valueOf(plan.getOrDefault("title", "查询结果")));
        result.put("chartType", String.valueOf(plan.getOrDefault("chart_type", "table")).toLowerCase(Locale.ROOT));
        result.put("xField", String.valueOf(plan.getOrDefault("x_field", "")));
        result.put("yField", String.valueOf(plan.getOrDefault("y_field", "")));
        result.put("columns", columns);
        result.put("rows", rows);
        result.put("summary", summary);
        return result;
    }

    /**
     * SQL 安全校验与规整（Druid AST 解析，LLM 输出不可信）。
     * 仅放行单条 SELECT：无分号/多语句、无 CTE、无 INTO、无加锁读、
     * 所有 FROM/JOIN 表在白名单、无通配列、无敏感列、无危险函数；无顶层 LIMIT 时自动补 LIMIT 100。
     */
    String validateAndSanitize(String rawSql) {
        if (rawSql == null || rawSql.trim().isEmpty()) {
            throw new BaseException("未生成有效 SQL");
        }
        String sql = rawSql.trim();
        // 去掉结尾分号；只要还含分号（多语句）一律拒绝
        if (sql.endsWith(";")) {
            sql = sql.substring(0, sql.length() - 1).trim();
        }
        if (sql.isEmpty()) {
            throw new BaseException("未生成有效 SQL");
        }
        if (sql.contains(";")) {
            throw reject(sql, "AI 生成的 SQL 包含多条语句，已拒绝执行");
        }
        // MySQL 可执行注释 /*! ... */ 会被服务端当 SQL 执行，解析器却视为注释，必须显式拒绝
        if (sql.contains("/*!")) {
            throw reject(sql, "AI 生成的 SQL 包含可执行注释，已拒绝执行");
        }

        List<SQLStatement> statements;
        try {
            SQLStatementParser parser = SQLParserUtils.createSQLStatementParser(sql, DbType.mysql);
            statements = parser.parseStatementList();
        } catch (Exception e) {
            throw reject(sql, "AI 生成的 SQL 无法解析，已拒绝执行");
        }
        if (statements == null || statements.size() != 1
                || !(statements.get(0) instanceof SQLSelectStatement selectStatement)) {
            throw reject(sql, "AI 生成的 SQL 不是单条 SELECT 查询，已拒绝执行");
        }
        SQLSelect select = selectStatement.getSelect();
        if (select == null || select.getQuery() == null) {
            throw reject(sql, "AI 生成的 SQL 不是单条 SELECT 查询，已拒绝执行");
        }
        if (select.getWithSubQuery() != null) {
            throw reject(sql, "AI 生成的 SQL 不支持 WITH/CTE，已拒绝执行");
        }

        validateSelectTree(sql, selectStatement);

        SQLSelectQuery topQuery = select.getQuery();
        boolean hasTopLevelLimit = topQuery instanceof SQLSelectQueryBlock topBlock && topBlock.getLimit() != null;
        if (!hasTopLevelLimit) {
            sql = sql + " LIMIT " + MAX_ROWS;
        }
        return sql;
    }

    private void validateSelectTree(String sql, SQLSelectStatement statement) {
        statement.accept(new SQLASTVisitorAdapter() {
            @Override
            public boolean visit(SQLExprTableSource x) {
                if (!(x.getExpr() instanceof SQLIdentifierExpr identifier)) {
                    throw reject(sql, "AI 生成的 SQL 引用了未授权的表（不支持库名限定或复杂表表达式），已拒绝执行");
                }
                String table = normalizeIdentifier(identifier.getName());
                if (!ALLOWED_TABLES.contains(table)) {
                    throw reject(sql, "AI 生成的 SQL 引用了未授权的表「" + table + "」，已拒绝执行");
                }
                return true;
            }

            @Override
            public boolean visit(SQLSelectItem x) {
                if (x.getExpr() instanceof SQLAllColumnExpr) {
                    throw reject(sql, "AI 生成的 SQL 不允许使用 SELECT *，请显式列出统计字段");
                }
                if (x.getExpr() instanceof SQLPropertyExpr property && "*".equals(property.getName())) {
                    throw reject(sql, "AI 生成的 SQL 不允许使用通配列（如 t.*），请显式列出统计字段");
                }
                return true;
            }

            @Override
            public boolean visit(SQLIdentifierExpr x) {
                checkSensitiveColumn(sql, x.getName());
                return true;
            }

            @Override
            public boolean visit(SQLPropertyExpr x) {
                checkSensitiveColumn(sql, x.getName());
                return true;
            }

            @Override
            public boolean visit(SQLMethodInvokeExpr x) {
                String name = normalizeIdentifier(x.getMethodName());
                if (FORBIDDEN_FUNCTIONS.contains(name)) {
                    throw reject(sql, "AI 生成的 SQL 使用了禁止的函数「" + name + "」，已拒绝执行");
                }
                return true;
            }

            @Override
            public boolean visit(SQLSelectQueryBlock x) {
                if (x.getInto() != null) {
                    throw reject(sql, "AI 生成的 SQL 包含 INTO 子句，已拒绝执行");
                }
                if (x.isForUpdate() || x.isForShare()) {
                    throw reject(sql, "AI 生成的 SQL 包含加锁读，已拒绝执行");
                }
                if (x instanceof MySqlSelectQueryBlock mysqlBlock) {
                    if (mysqlBlock.isLockInShareMode()) {
                        throw reject(sql, "AI 生成的 SQL 包含加锁读，已拒绝执行");
                    }
                    if (mysqlBlock.getProcedureName() != null) {
                        throw reject(sql, "AI 生成的 SQL 包含 PROCEDURE 子句，已拒绝执行");
                    }
                }
                return true;
            }
        });
    }

    private static void checkSensitiveColumn(String sql, String rawName) {
        String name = normalizeIdentifier(rawName);
        if (SENSITIVE_COLUMNS.contains(name)) {
            throw reject(sql, "AI 生成的 SQL 查询了敏感字段「" + name + "」，已拒绝执行");
        }
    }

    /** 去掉反引号并转小写，防止 `table` / `column` 形式绕过白名单与黑名单 */
    private static String normalizeIdentifier(String name) {
        if (name == null) {
            return "";
        }
        String normalized = name.trim();
        if (normalized.length() >= 2 && normalized.startsWith("`") && normalized.endsWith("`")) {
            normalized = normalized.substring(1, normalized.length() - 1).replace("``", "`");
        }
        return normalized.toLowerCase(Locale.ROOT);
    }

    private static BaseException reject(String sql, String reason) {
        log.warn("[ChatBI] SQL 校验未通过: reason={}, sql={}", reason, sql);
        return new BaseException(reason);
    }

    private JdbcTemplate chatBiJdbcTemplate() {
        JdbcTemplate t = chatBiJdbc;
        if (t == null) {
            synchronized (this) {
                t = chatBiJdbc;
                if (t == null) {
                    t = new JdbcTemplate(resolveExecutionDataSource());
                    t.setMaxRows(MAX_ROWS);
                    t.setQueryTimeout(QUERY_TIMEOUT_SECONDS);
                    chatBiJdbc = t;
                }
            }
        }
        return t;
    }

    /**
     * 执行数据源选择：配置了只读账号则惰性创建独立 Druid 连接池；
     * 未配置时仅告警并回退主数据源（生产环境由 require-readonly 在启动阶段拦截）。
     */
    private DataSource resolveExecutionDataSource() {
        if (!chatBiProperties.isReadonlyConfigured()) {
            log.warn("[ChatBI] 未配置只读数据源（stellar.chatbi.readonly-url / readonly-username），"
                    + "回退主数据源执行；生产环境必须配置专用只读账号");
            return dataSource;
        }
        DruidDataSource readonly = new DruidDataSource();
        readonly.setName("chatbi-readonly");
        readonly.setDriverClassName(chatBiProperties.getReadonlyDriverClassName());
        readonly.setUrl(chatBiProperties.getReadonlyUrl());
        readonly.setUsername(chatBiProperties.getReadonlyUsername());
        readonly.setPassword(chatBiProperties.getReadonlyPassword());
        readonly.setInitialSize(0);
        readonly.setMinIdle(0);
        readonly.setMaxActive(5);
        readonly.setMaxWait(3000);
        readonly.setValidationQuery("SELECT 1");
        readonly.setTestWhileIdle(true);
        readonly.setTestOnBorrow(false);
        readonly.setTestOnReturn(false);
        ownedReadonlyDataSource = readonly;
        log.info("[ChatBI] 已启用专用只读数据源执行查询, user={}", chatBiProperties.getReadonlyUsername());
        return readonly;
    }

    @PreDestroy
    void closeReadonlyDataSource() {
        DruidDataSource readonly = ownedReadonlyDataSource;
        if (readonly != null) {
            try {
                readonly.close();
            } catch (Exception e) {
                log.warn("[ChatBI] 关闭只读数据源异常: {}", e.getMessage());
            }
        }
    }

    private static String toJson(Object obj) {
        try {
            return MAPPER.writeValueAsString(obj);
        } catch (Exception e) {
            throw new RuntimeException("查询结果序列化失败", e);
        }
    }
}
