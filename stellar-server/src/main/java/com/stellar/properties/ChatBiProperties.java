package com.stellar.properties;

import jakarta.annotation.PostConstruct;
import lombok.Data;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;

/**
 * ChatBI 执行数据源配置。
 *
 * <p>ChatBI 执行 LLM 生成的 SQL，必须走独立只读账号（建议 {@code stellar_chatbi}，
 * 仅授予 8 张统计白名单表的 SELECT 权限，见 {@code sql/stellar_chatbi_readonly.sql}），
 * 与主业务数据源物理隔离；即使未来 SQL 校验被绕过，数据库层也只读且只能读白名单表。</p>
 *
 * <p>开发/CI 未配置时回退主数据源并打印 WARN；生产 profile 通过
 * {@code stellar.chatbi.require-readonly=true} 强制要求配置，缺失则启动失败。</p>
 */
@Data
@Component
@ConfigurationProperties(prefix = "stellar.chatbi")
public class ChatBiProperties {

    /** 只读数据源 JDBC URL（建议 URL 中不要带 allowMultiQueries=true） */
    private String readonlyUrl;

    /** 只读账号用户名（stellar_chatbi） */
    private String readonlyUsername;

    /** 只读账号密码 */
    private String readonlyPassword;

    /** 只读数据源驱动类名 */
    private String readonlyDriverClassName = "com.mysql.cj.jdbc.Driver";

    /** true=未配置只读数据源时启动失败（生产环境必须开启） */
    private boolean requireReadonly = false;

    public boolean isReadonlyConfigured() {
        return StringUtils.hasText(readonlyUrl) && StringUtils.hasText(readonlyUsername);
    }

    @PostConstruct
    void validate() {
        if (requireReadonly && !isReadonlyConfigured()) {
            throw new IllegalStateException(
                    "ChatBI 已要求只读数据源（stellar.chatbi.require-readonly=true），"
                            + "但未配置 stellar.chatbi.readonly-url / readonly-username；"
                            + "请配置只读账号（环境变量 CHATBI_DB_URL / CHATBI_DB_USERNAME / CHATBI_DB_PASSWORD）");
        }
    }
}
