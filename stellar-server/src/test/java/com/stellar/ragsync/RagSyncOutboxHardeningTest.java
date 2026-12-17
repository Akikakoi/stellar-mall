package com.stellar.ragsync;

import com.stellar.entity.RagSyncOutbox;
import com.stellar.json.JacksonObjectMapper;
import com.stellar.ragsync.client.RagSyncClient;
import com.stellar.ragsync.mapper.RagSyncOutboxMapper;
import com.stellar.ragsync.service.RagSyncService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.mockito.Mockito;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.data.elasticsearch.core.ElasticsearchOperations;
import org.springframework.jdbc.core.JdbcTemplate;
import org.junit.jupiter.api.AfterEach;

import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

/**
 * RAG Outbox 生产化加固：文档 biz_id 非空、处理租约互斥、失败退避、
 * 终态失败清空退避时间、手动重试尊重租约、已同步历史清理。
 */
@SpringBootTest(properties = "stellar.elasticsearch.enabled=false")
class RagSyncOutboxHardeningTest {

    @Autowired
    private RagSyncService ragSyncService;
    @Autowired
    private RagSyncOutboxMapper outboxMapper;
    @Autowired
    private JdbcTemplate jdbcTemplate;

    @MockBean
    private RagSyncClient ragSyncClient;
    @MockBean
    private ElasticsearchOperations elasticsearchOperations;
    @MockBean
    private co.elastic.clients.elasticsearch.ElasticsearchClient elasticsearchClient;

    private final List<Long> createdIds = new ArrayList<>();

    @BeforeEach
    void setUp() {
        Mockito.reset(ragSyncClient);
        when(ragSyncClient.syncDoc(any())).thenReturn(true);
    }

    @AfterEach
    void cleanUp() {
        for (Long id : createdIds) {
            jdbcTemplate.update("DELETE FROM stellar_rag_sync_outbox WHERE id = ?", id);
        }
        createdIds.clear();
    }

    private Long enqueueDoc(String docId) {
        Long id = ragSyncService.enqueueDocSync(docId, "DOC", "标题-" + docId,
                "内容-" + docId, "SAVE", 1, null);
        createdIds.add(id);
        return id;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> parsePayload(String json) throws Exception {
        return new JacksonObjectMapper().readValue(json, Map.class);
    }

    @Test
    @DisplayName("文档同步入队 → bizId 非空占位，真实 doc_id 保留在 payload 并传给 RAG")
    void enqueueDocSync_setsNonNullBizIdAndPayloadRetainsDocId() throws Exception {
        String docId = "policy-doc-中文-42";
        Long id = ragSyncService.enqueueDocSync(docId, "POLICY", "隐私政策", "正文内容", "SAVE", 1, "policy");
        createdIds.add(id);

        RagSyncOutbox box = outboxMapper.getById(id);
        assertNotNull(box);
        assertNotNull(box.getBizId(), "biz_id 为 NOT NULL 列，文档同步必须写入合成 bizId");
        assertEquals("POLICY", box.getBizType());
        assertEquals(0, box.getSynced());
        assertEquals(0, box.getFailed());
        assertNotNull(box.getNextRetryTime());
        assertNull(box.getLockedUntil());

        Map<String, Object> payload = parsePayload(box.getPayloadJson());
        assertEquals(docId, payload.get("doc_id"));
        assertEquals("隐私政策", payload.get("title"));
        assertEquals("正文内容", payload.get("content_md"));
        assertEquals("policy", payload.get("tags"));

        ragSyncService.processPendingOne(id);

        @SuppressWarnings("unchecked")
        ArgumentCaptor<Map<String, Object>> payloadCap = ArgumentCaptor.forClass(Map.class);
        verify(ragSyncClient, times(1)).syncDoc(payloadCap.capture());
        assertEquals(docId, payloadCap.getValue().get("doc_id"), "同步给 RAG 的 payload 必须保留原始字符串 doc_id");
        assertEquals("正文内容", payloadCap.getValue().get("content_md"));

        RagSyncOutbox synced = outboxMapper.getById(id);
        assertEquals(1, synced.getSynced());
        assertEquals(1, synced.getRetryCount());
        assertEquals("", synced.getLastErrorMsg());
        assertNull(synced.getLockedUntil());
        assertNull(synced.getNextRetryTime());
    }

    @Test
    @DisplayName("处理租约互斥：有效租约内并发处理/重置均被拒绝，租约过期后可接管")
    void claimLease_blocksConcurrentProcessing_untilExpired() {
        Long id = enqueueDoc("lease-doc");
        LocalDateTime now = LocalDateTime.now();

        assertEquals(1, outboxMapper.claimForProcessing(id, now, now.plusMinutes(5)));
        assertEquals(0, outboxMapper.claimForProcessing(id, now, now.plusMinutes(5)),
                "有效租约内不可重复抢占");
        assertEquals(0, outboxMapper.resetForRetry(id, now),
                "有效租约内不可人工重置");

        ragSyncService.processPendingOne(id);
        verify(ragSyncClient, never()).syncDoc(any());
        RagSyncOutbox locked = outboxMapper.getById(id);
        assertEquals(0, locked.getSynced());
        assertEquals(0, locked.getRetryCount());
        assertNotNull(locked.getLockedUntil());

        jdbcTemplate.update("UPDATE stellar_rag_sync_outbox SET locked_until = ? WHERE id = ?",
                Timestamp.valueOf(LocalDateTime.now().minusMinutes(1)), id);
        ragSyncService.processPendingOne(id);

        verify(ragSyncClient, times(1)).syncDoc(any());
        RagSyncOutbox synced = outboxMapper.getById(id);
        assertEquals(1, synced.getSynced());
        assertEquals(1, synced.getRetryCount());
        assertNull(synced.getLockedUntil());
    }

    @Test
    @DisplayName("失败清空租约并设置退避：批量拉取跳过未到期记录，单条直接重试仍可成功")
    void failureClearsLeaseAndBacksOffBatch_butDirectRetryStillWorks() {
        Long id = enqueueDoc("backoff-doc");
        when(ragSyncClient.syncDoc(any())).thenThrow(new RuntimeException("rag down"));

        ragSyncService.processPendingOne(id);

        RagSyncOutbox failed = outboxMapper.getById(id);
        assertEquals(0, failed.getSynced());
        assertEquals(0, failed.getFailed());
        assertEquals(1, failed.getRetryCount());
        assertNull(failed.getLockedUntil(), "失败后必须释放租约");
        assertTrue(failed.getLastErrorMsg().contains("rag down"));
        assertNotNull(failed.getNextRetryTime());
        assertTrue(failed.getNextRetryTime().isAfter(LocalDateTime.now().plusSeconds(20)),
                "首次失败应进入指数退避窗口");

        assertTrue(outboxMapper.listPending(100, LocalDateTime.now()).stream()
                .noneMatch(b -> id.equals(b.getId())), "未到重试时间的记录不应被批量拉取");
        assertEquals(0, ragSyncService.processPendingBatch(100));

        doReturn(true).when(ragSyncClient).syncDoc(any());
        ragSyncService.processPendingOne(id);

        verify(ragSyncClient, times(2)).syncDoc(any());
        RagSyncOutbox synced = outboxMapper.getById(id);
        assertEquals(1, synced.getSynced());
        assertEquals(2, synced.getRetryCount());
        assertNull(synced.getNextRetryTime(), "成功后应清空退避时间");
        assertNull(synced.getLockedUntil());
    }

    @Test
    @DisplayName("达到最大尝试次数 → failed=1 终态失败，且不再设置下次重试时间")
    void terminalFailure_marksFailedWithNoNextRetry() {
        Long id = enqueueDoc("dead-doc");
        when(ragSyncClient.syncDoc(any()))
                .thenThrow(new RuntimeException("rag down 1"))
                .thenThrow(new RuntimeException("rag down 2"))
                .thenThrow(new RuntimeException("rag down 3"));

        for (int i = 0; i < 3; i++) {
            ragSyncService.processPendingOne(id);
        }

        verify(ragSyncClient, times(3)).syncDoc(any());
        RagSyncOutbox failed = outboxMapper.getById(id);
        assertEquals(0, failed.getSynced());
        assertEquals(1, failed.getFailed());
        assertEquals(3, failed.getRetryCount());
        assertNull(failed.getNextRetryTime());
        assertNull(failed.getLockedUntil());
        assertTrue(failed.getLastErrorMsg().contains("rag down 3"));

        ragSyncService.processPendingOne(id);
        verify(ragSyncClient, times(3)).syncDoc(any());
    }

    @Test
    @DisplayName("管理员重试：有效租约内跳过；租约过期后重置并重新同步")
    void retryOne_respectsActiveLeaseAndResetsWhenExpired() {
        Long id = enqueueDoc("retry-doc");
        LocalDateTime now = LocalDateTime.now();
        assertEquals(1, outboxMapper.claimForProcessing(id, now, now.plusMinutes(5)));

        ragSyncService.retryOne(id);

        verify(ragSyncClient, never()).syncDoc(any());
        RagSyncOutbox stillLocked = outboxMapper.getById(id);
        assertNotNull(stillLocked.getLockedUntil());
        assertEquals(0, stillLocked.getRetryCount());

        jdbcTemplate.update("UPDATE stellar_rag_sync_outbox SET locked_until = ? WHERE id = ?",
                Timestamp.valueOf(LocalDateTime.now().minusMinutes(1)), id);
        ragSyncService.retryOne(id);

        verify(ragSyncClient, times(1)).syncDoc(any());
        RagSyncOutbox synced = outboxMapper.getById(id);
        assertEquals(1, synced.getSynced());
        assertEquals(1, synced.getRetryCount());
        assertNull(synced.getLockedUntil());
        assertNull(synced.getNextRetryTime());
    }

    @Test
    @DisplayName("清理历史：仅删除超过保留期的已同步记录，保留近期已同步与待处理记录")
    void cleanupSynced_deletesOnlyOldSyncedRows() {
        Long oldId = enqueueDoc("cleanup-old");
        Long recentId = enqueueDoc("cleanup-recent");
        Long pendingId = enqueueDoc("cleanup-pending");

        ragSyncService.processPendingOne(oldId);
        ragSyncService.processPendingOne(recentId);
        verify(ragSyncClient, times(2)).syncDoc(any());

        jdbcTemplate.update("UPDATE stellar_rag_sync_outbox SET update_time = ? WHERE id = ?",
                Timestamp.valueOf(LocalDateTime.now().minusDays(40)), oldId);
        jdbcTemplate.update("UPDATE stellar_rag_sync_outbox SET update_time = ? WHERE id = ?",
                Timestamp.valueOf(LocalDateTime.now().minusDays(5)), recentId);

        int deleted = ragSyncService.cleanupSynced(30);

        assertEquals(1, deleted);
        assertNull(outboxMapper.getById(oldId), "超过 30 天的已同步记录应被清理");
        assertNotNull(outboxMapper.getById(recentId), "保留期内的已同步记录不能删除");
        assertNotNull(outboxMapper.getById(pendingId), "待处理记录不能被清理");
        assertEquals(0, ragSyncService.cleanupSynced(0), "非正保留天数不执行清理");
        assertNotNull(outboxMapper.getById(recentId));
    }
}
