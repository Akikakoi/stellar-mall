package com.stellar.ragsync;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.stellar.entity.Sku;
import com.stellar.entity.Spu;
import com.stellar.ragsync.client.impl.DefaultRagSyncClient;
import com.stellar.ragsync.config.RagSyncProperties;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Mall(Java) → RAG(Python) SPU 同步报文的跨语言契约测试。
 *
 * <p>与 rag-backend/tests/test_sync_contract.py 共用仓库根目录的
 * contracts/rag_sync_spu.json：Java 侧校验序列化输出包含全部必发字段且没有
 * 未登记字段；Python 侧校验 SyncSpuRequest 能接收同一套字段。任一侧擅自
 * 改字段名/删字段，都会有一边失败。</p>
 */
class RagSyncPayloadContractTest {

    private static final ObjectMapper MAPPER = new ObjectMapper();

    @Test
    @DisplayName("buildSpuPayload 输出与 contracts/rag_sync_spu.json 一致")
    void buildSpuPayloadMatchesSharedContract() throws Exception {
        JsonNode contract = MAPPER.readTree(contractFile().toFile());
        Map<String, String> required = toStringMap(contract.get("request_required"));
        Map<String, String> optional = toStringMap(contract.get("request_optional"));

        Map<String, Object> payload = buildPayload("这是一段商品详情");

        for (Map.Entry<String, String> entry : required.entrySet()) {
            String field = entry.getKey();
            assertTrue(payload.containsKey(field), "Java 同步报文缺少契约必发字段: " + field);
            assertTrue(matchesType(entry.getValue(), payload.get(field)),
                    "字段 " + field + " 类型不符契约 " + entry.getValue() + "，实际值: " + payload.get(field));
        }
        Set<String> allowed = new HashSet<>(required.keySet());
        allowed.addAll(optional.keySet());
        for (String field : payload.keySet()) {
            assertTrue(allowed.contains(field), "Java 发送了契约未登记字段: " + field);
        }

        List<?> tags = (List<?>) payload.get("tags");
        assertTrue(tags.contains("mall_spu"), "tags 应包含 mall_spu");
        assertTrue(tags.contains("on_shelf"), "上架商品的 tags 应包含 on_shelf");
        assertTrue(String.valueOf(payload.get("spec_table_markdown")).startsWith("| 规格 |"),
                "有 SKU 时应输出 Markdown 规格表");
    }

    @Test
    @DisplayName("description_md 为空时兜底文本仍满足 Python 端 min_length=1")
    void blankDescriptionFallsBackToNonEmptyText() {
        Map<String, Object> payload = buildPayload("   ");
        String description = (String) payload.get("description_md");
        assertNotNull(description);
        assertTrue(!description.trim().isEmpty(), "description_md 不能为空（Python 端 pydantic min_length=1）");
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> buildPayload(String descriptionMd) {
        DefaultRagSyncClient client = new DefaultRagSyncClient(new RagSyncProperties());
        Spu spu = new Spu();
        spu.setId(42L);
        spu.setName("契约测试商品");
        spu.setSubTitle("副标题");
        spu.setStatus(1);
        spu.setMinPrice(new BigDecimal("99.50"));
        spu.setMainImage("https://example.com/a.png");
        spu.setDescriptionMd(descriptionMd);
        spu.setSkuCount(1);
        spu.setCategoryName("手机");

        Sku sku = new Sku();
        sku.setId(1001L);
        sku.setSpuId(42L);
        sku.setName("契约测试商品 · 黑色");
        sku.setSpecs("颜色:黑");
        sku.setPrice(new BigDecimal("99.50"));
        sku.setStock(10);
        spu.setSkuList(List.of(sku));

        Map<String, Object> payload = ReflectionTestUtils.invokeMethod(client, "buildSpuPayload", spu);
        assertNotNull(payload, "buildSpuPayload 返回空");
        return payload;
    }

    /** 从工作目录向上找仓库根的 contracts/rag_sync_spu.json（兼容 Maven 模块目录与 IDE 根目录两种 cwd）。 */
    private static Path contractFile() {
        Path dir = Path.of(System.getProperty("user.dir")).toAbsolutePath();
        for (int i = 0; i < 4 && dir != null; i++, dir = dir.getParent()) {
            Path candidate = dir.resolve("contracts").resolve("rag_sync_spu.json");
            if (Files.exists(candidate)) {
                return candidate;
            }
        }
        throw new IllegalStateException("找不到 contracts/rag_sync_spu.json，当前目录: " + System.getProperty("user.dir"));
    }

    private static Map<String, String> toStringMap(JsonNode node) {
        Map<String, String> result = new LinkedHashMap<>();
        node.fields().forEachRemaining(e -> result.put(e.getKey(), e.getValue().asText()));
        return result;
    }

    private static boolean matchesType(String expected, Object value) {
        return switch (expected) {
            case "number" -> value instanceof Number;
            case "string" -> value instanceof String;
            case "boolean" -> value instanceof Boolean;
            case "array" -> value instanceof List<?>;
            case "object" -> value instanceof Map<?, ?>;
            default -> throw new IllegalArgumentException("契约文件存在未知类型声明: " + expected);
        };
    }
}
