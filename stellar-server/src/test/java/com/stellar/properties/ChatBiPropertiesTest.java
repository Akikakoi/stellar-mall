package com.stellar.properties;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

@DisplayName("ChatBiProperties — 只读数据源配置校验")
class ChatBiPropertiesTest {

    @Test
    @DisplayName("require-readonly=true 且未配置 → 启动校验失败")
    void requireReadonlyWithoutConfig_failsFast() {
        ChatBiProperties props = new ChatBiProperties();
        props.setRequireReadonly(true);
        IllegalStateException ex = assertThrows(IllegalStateException.class, props::validate);
        assertTrue(ex.getMessage().contains("require-readonly"));
    }

    @Test
    @DisplayName("require-readonly=true 且已配置 url/username → 校验通过")
    void requireReadonlyWithConfig_passes() {
        ChatBiProperties props = new ChatBiProperties();
        props.setRequireReadonly(true);
        props.setReadonlyUrl("jdbc:mysql://127.0.0.1:3306/stellar_mall");
        props.setReadonlyUsername("stellar_chatbi");
        assertDoesNotThrow(props::validate);
    }

    @Test
    @DisplayName("默认不强制只读；空白 url/username 视为未配置")
    void defaultsAndBlankDetection() {
        ChatBiProperties props = new ChatBiProperties();
        assertFalse(props.isRequireReadonly());
        assertFalse(props.isReadonlyConfigured());
        assertDoesNotThrow(props::validate);

        props.setReadonlyUrl("   ");
        props.setReadonlyUsername("stellar_chatbi");
        assertFalse(props.isReadonlyConfigured());

        props.setReadonlyUrl("jdbc:mysql://127.0.0.1:3306/stellar_mall");
        props.setReadonlyUsername(" ");
        assertFalse(props.isReadonlyConfigured());

        props.setReadonlyUsername("stellar_chatbi");
        assertTrue(props.isReadonlyConfigured());
    }
}
