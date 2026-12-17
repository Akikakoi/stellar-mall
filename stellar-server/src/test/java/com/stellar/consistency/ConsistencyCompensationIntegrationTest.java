package com.stellar.consistency;

import com.stellar.entity.ConsistencyTask;
import com.stellar.mapper.ConsistencyTaskMapper;
import com.stellar.result.PageResult;
import com.stellar.service.ConsistencyTaskService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.data.elasticsearch.core.ElasticsearchOperations;
import org.springframework.jdbc.core.JdbcTemplate;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/**
 * 最终一致性补偿链路（H2 真 SQL）：入队去重、任务状态机、销量台账 exactly-once、
 * 失败回滚与手动重试。
 */
@SpringBootTest(properties = "stellar.elasticsearch.enabled=false")
class ConsistencyCompensationIntegrationTest {

    private static final long ORDER_ID = 91001L;
    private static final long FAIL_ORDER_ID = 91002L;
    private static final long SPU_ID = 91001L;
    private static final long SKU_ID = 91001L;

    @Autowired
    private ConsistencyTaskService consistencyTaskService;
    @Autowired
    private ConsistencyTaskProcessor processor;
    @Autowired
    private ConsistencyTaskMapper taskMapper;
    @Autowired
    private JdbcTemplate jdbcTemplate;

    @MockBean
    private ElasticsearchOperations elasticsearchOperations;
    @MockBean
    private co.elastic.clients.elasticsearch.ElasticsearchClient elasticsearchClient;

    @BeforeEach
    @AfterEach
    void cleanUp() {
        jdbcTemplate.update("DELETE FROM stellar_consistency_task WHERE biz_id IN (?, ?)",
                String.valueOf(ORDER_ID), String.valueOf(FAIL_ORDER_ID));
        jdbcTemplate.update("DELETE FROM stellar_consistency_task WHERE biz_key LIKE ? OR biz_key LIKE ?",
                "%" + ORDER_ID + "%", "%" + FAIL_ORDER_ID + "%");
        jdbcTemplate.update("DELETE FROM stellar_sales_ledger WHERE order_id IN (?, ?)",
                ORDER_ID, FAIL_ORDER_ID);
        jdbcTemplate.update("DELETE FROM stellar_mall_order_item WHERE order_id IN (?, ?)",
                ORDER_ID, FAIL_ORDER_ID);
        jdbcTemplate.update("DELETE FROM stellar_spu WHERE id = ?", SPU_ID);
    }

    private void insertSpu() {
        LocalDateTime now = LocalDateTime.now();
        jdbcTemplate.update("INSERT INTO stellar_spu "
                        + "(id, name, sale_count, create_time, create_user, update_time, update_user) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?)",
                SPU_ID, "一致性集成测试SPU", 0, now, 0L, now, 0L);
    }

    private void insertOrderItem(long orderId, int qty) {
        jdbcTemplate.update("INSERT INTO stellar_mall_order_item "
                        + "(order_id, spu_id, sku_id, spu_name, price, qty, subtotal) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?)",
                orderId, SPU_ID, SKU_ID, "一致性集成测试商品",
                new BigDecimal("10.00"), qty, new BigDecimal("10.00").multiply(BigDecimal.valueOf(qty)));
    }

    private int saleCount() {
        Integer count = jdbcTemplate.queryForObject(
                "SELECT sale_count FROM stellar_spu WHERE id = ?", Integer.class, SPU_ID);
        return count == null ? -1 : count;
    }

    private int ledgerCount(long orderId, String opType) {
        Integer count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM stellar_sales_ledger WHERE order_id = ? AND op_type = ?",
                Integer.class, orderId, opType);
        return count == null ? -1 : count;
    }

    @Test
    @DisplayName("销量补偿：入队去重 + 重试 exactly-once + 回减同样幂等")
    void salesIncrementAndDecrement_areExactlyOnceAcrossRetries() {
        insertSpu();
        insertOrderItem(ORDER_ID, 2);

        Map<String, Object> incrPayload = new HashMap<>();
        incrPayload.put("orderId", String.valueOf(ORDER_ID));
        Long incrTaskId = consistencyTaskService.enqueue(ConsistencyTaskType.SALES_INCR,
                "SALES_INCR:" + ORDER_ID, String.valueOf(ORDER_ID), incrPayload);
        Long duplicateId = consistencyTaskService.enqueue(ConsistencyTaskType.SALES_INCR,
                "SALES_INCR:" + ORDER_ID, String.valueOf(ORDER_ID), incrPayload);
        assertEquals(incrTaskId, duplicateId, "相同 bizKey 重复入队应复用已有任务");

        assertEquals(0, saleCount());
        assertTrue(processor.processOne(incrTaskId));
        assertEquals(2, saleCount(), "销量累加应只生效一次");
        assertEquals(1, ledgerCount(ORDER_ID, "INCR"));
        ConsistencyTask succeeded = taskMapper.getById(incrTaskId);
        assertEquals(ConsistencyTask.STATUS_SUCCESS, succeeded.getStatus());
        assertEquals(1, succeeded.getRetryCount());
        assertEquals("", succeeded.getLastErrorMsg());

        // 模拟“下游已生效但任务未标记成功”后的重试：台账拦截，销量不重复累加
        assertEquals(1, taskMapper.resetForRetry(incrTaskId, LocalDateTime.now()));
        assertTrue(processor.processOne(incrTaskId));
        assertEquals(2, saleCount(), "重试后销量不能再次累加");
        assertEquals(1, ledgerCount(ORDER_ID, "INCR"));

        Map<String, Object> decrPayload = new HashMap<>();
        decrPayload.put("orderId", String.valueOf(ORDER_ID));
        decrPayload.put("skuId", String.valueOf(SKU_ID));
        Long decrTaskId = consistencyTaskService.enqueue(ConsistencyTaskType.SALES_DECR,
                "SALES_DECR:" + ORDER_ID + ":" + SKU_ID, String.valueOf(ORDER_ID), decrPayload);
        assertTrue(processor.processOne(decrTaskId));
        assertEquals(0, saleCount());
        assertEquals(1, ledgerCount(ORDER_ID, "DECR"));

        assertEquals(1, taskMapper.resetForRetry(decrTaskId, LocalDateTime.now()));
        assertTrue(processor.processOne(decrTaskId));
        assertEquals(0, saleCount(), "重试后销量不能重复回减");
        assertEquals(1, ledgerCount(ORDER_ID, "DECR"));
    }

    @Test
    @DisplayName("补偿失败：台账随 REQUIRES_NEW 回滚，任务退避待重试；修复后手动重试成功")
    void failedCompensation_rollsBackLedgerAndBacksOff_thenManualRetrySucceeds() {
        // 故意不插入 SPU：销量更新影响 0 行 → 抛异常
        insertOrderItem(FAIL_ORDER_ID, 1);
        Map<String, Object> payload = new HashMap<>();
        payload.put("orderId", String.valueOf(FAIL_ORDER_ID));
        Long taskId = consistencyTaskService.enqueue(ConsistencyTaskType.SALES_INCR,
                "SALES_INCR:" + FAIL_ORDER_ID, String.valueOf(FAIL_ORDER_ID), payload);

        assertFalse(processor.processOne(taskId));

        ConsistencyTask failed = taskMapper.getById(taskId);
        assertEquals(ConsistencyTask.STATUS_PENDING, failed.getStatus());
        assertEquals(1, failed.getRetryCount());
        assertTrue(failed.getLastErrorMsg().contains("SPU"),
                "失败原因应透传，实际: " + failed.getLastErrorMsg());
        assertNotNull(failed.getNextRetryTime());
        assertTrue(failed.getNextRetryTime().isAfter(LocalDateTime.now().plusSeconds(10)),
                "首次失败应进入退避窗口");
        assertEquals(0, ledgerCount(FAIL_ORDER_ID, "INCR"),
                "失败事务必须回滚台账，否则重试会被误判为已执行");

        // 修复数据后管理员手动重试：忽略退避时间立即执行
        insertSpu();
        assertTrue(processor.retryTask(taskId));
        ConsistencyTask succeeded = taskMapper.getById(taskId);
        assertEquals(ConsistencyTask.STATUS_SUCCESS, succeeded.getStatus());
        assertEquals(1, succeeded.getRetryCount());
        assertEquals(1, saleCount());
        assertEquals(1, ledgerCount(FAIL_ORDER_ID, "INCR"));
    }

    @Test
    @DisplayName("任务服务：存在性去重、条件分页、统计与独立事务入队")
    void taskService_dedupPageAndStats() {
        Map<String, Object> payload = new HashMap<>();
        payload.put("orderId", String.valueOf(ORDER_ID));
        Long first = consistencyTaskService.enqueue(ConsistencyTaskType.SALES_INCR,
                "SALES_INCR:" + ORDER_ID, String.valueOf(ORDER_ID), payload);
        Long second = consistencyTaskService.enqueueInNewTransaction(ConsistencyTaskType.SALES_INCR,
                "SALES_INCR:" + ORDER_ID, String.valueOf(ORDER_ID), payload);
        consistencyTaskService.enqueue(ConsistencyTaskType.SALES_DECR,
                "SALES_DECR:" + ORDER_ID + ":" + SKU_ID, String.valueOf(ORDER_ID), payload);

        assertEquals(first, second);

        PageResult pending = consistencyTaskService.pageTasks(
                1, 10, ConsistencyTask.STATUS_PENDING, "SALES_INCR", String.valueOf(ORDER_ID));
        assertEquals(1L, pending.getTotal());
        List<?> records = pending.getRecords();
        assertEquals(1, records.size());
        ConsistencyTask row = (ConsistencyTask) records.get(0);
        assertEquals("SALES_INCR:" + ORDER_ID, row.getBizKey());

        PageResult empty = consistencyTaskService.pageTasks(
                1, 10, ConsistencyTask.STATUS_SUCCESS, "SALES_INCR", String.valueOf(ORDER_ID));
        assertEquals(0L, empty.getTotal());
        assertTrue(empty.getRecords().isEmpty());

        Map<String, Long> stats = consistencyTaskService.stats();
        assertTrue(stats.get("total") >= 2);
        assertTrue(stats.get("pending") >= 2);
        assertNotNull(stats.get("processing"));
        assertNotNull(stats.get("success"));
        assertNotNull(stats.get("dead"));

        Integer count = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM stellar_consistency_task WHERE biz_key = ?",
                Integer.class, "SALES_INCR:" + ORDER_ID);
        assertEquals(1, count, "唯一键去重后仅保留一条任务");
    }
}
