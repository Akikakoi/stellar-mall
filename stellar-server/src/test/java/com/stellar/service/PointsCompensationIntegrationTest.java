package com.stellar.service;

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

import static org.junit.jupiter.api.Assertions.*;

/**
 * 积分补偿与幂等（H2 真 SQL）：奖励流水去重、冻结净额消费/解冻、
 * 售后单维度按比例退积分与可退上限。
 */
@SpringBootTest(properties = "stellar.elasticsearch.enabled=false")
class PointsCompensationIntegrationTest {

    private static final long USER_ID = 92001L;
    private static final long ORDER_ID = 92001L;

    @Autowired
    private PointsService pointsService;
    @Autowired
    private JdbcTemplate jdbcTemplate;

    @MockBean
    private ElasticsearchOperations elasticsearchOperations;
    @MockBean
    private co.elastic.clients.elasticsearch.ElasticsearchClient elasticsearchClient;

    @BeforeEach
    @AfterEach
    void cleanUp() {
        jdbcTemplate.update("DELETE FROM stellar_points_record WHERE user_id = ?", USER_ID);
        jdbcTemplate.update("DELETE FROM stellar_points_payment WHERE order_id = ?", ORDER_ID);
        jdbcTemplate.update("DELETE FROM stellar_user_points WHERE user_id = ?", USER_ID);
        jdbcTemplate.update("DELETE FROM stellar_consistency_task WHERE biz_id = ?", String.valueOf(ORDER_ID));
        jdbcTemplate.update("DELETE FROM stellar_mall_order_item WHERE order_id = ?", ORDER_ID);
        jdbcTemplate.update("DELETE FROM stellar_mall_order WHERE id = ?", ORDER_ID);
    }

    private void insertUserPoints(int total, int available, int frozen, int earned, int spent) {
        jdbcTemplate.update("INSERT INTO stellar_user_points "
                        + "(user_id, total_points, available_points, frozen_points, total_earned, "
                        + "total_spent, version, create_time, update_time) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                USER_ID, total, available, frozen, earned, spent, 0,
                LocalDateTime.now(), LocalDateTime.now());
    }

    private void insertPayment(int points, String amount, int type) {
        jdbcTemplate.update("INSERT INTO stellar_points_payment "
                        + "(order_id, user_id, points, amount, type, biz_desc, create_time) "
                        + "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ORDER_ID, USER_ID, points, new BigDecimal(amount), type, "测试记录", LocalDateTime.now());
    }

    private int availablePoints() {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT available_points FROM stellar_user_points WHERE user_id = ?", Integer.class, USER_ID);
        return v == null ? -1 : v;
    }

    private int frozenPoints() {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT frozen_points FROM stellar_user_points WHERE user_id = ?", Integer.class, USER_ID);
        return v == null ? -1 : v;
    }

    private int totalPoints() {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT total_points FROM stellar_user_points WHERE user_id = ?", Integer.class, USER_ID);
        return v == null ? -1 : v;
    }

    private int totalSpentPoints() {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT total_spent FROM stellar_user_points WHERE user_id = ?", Integer.class, USER_ID);
        return v == null ? -1 : v;
    }

    private int countPayments(int type) {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM stellar_points_payment WHERE order_id = ? AND type = ?",
                Integer.class, ORDER_ID, type);
        return v == null ? -1 : v;
    }

    private int sumPaymentPoints(int type) {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT COALESCE(SUM(points), 0) FROM stellar_points_payment WHERE order_id = ? AND type = ?",
                Integer.class, ORDER_ID, type);
        return v == null ? -1 : v;
    }

    private int countRecords(String bizType, String bizId) {
        Integer v = jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM stellar_points_record WHERE user_id = ? AND biz_type = ? AND biz_id = ?",
                Integer.class, USER_ID, bizType, bizId);
        return v == null ? -1 : v;
    }

    @Test
    @DisplayName("售后单维度退积分：同 key 幂等，不同 key 累计不超过已扣积分")
    void refundPoints_keyedIdempotencyAndCap() {
        insertUserPoints(50, 50, 0, 0, 0);
        insertPayment(100, "10.00", 2);

        int first = pointsService.refundPointsForOrder(
                USER_ID, ORDER_ID, new BigDecimal("0.5"), "A1");
        assertEquals(50, first);
        assertEquals(100, availablePoints());
        assertEquals(100, totalPoints());
        assertEquals(1, countPayments(3));
        assertEquals(50, sumPaymentPoints(3));
        assertEquals(1, countRecords("ORDER_REFUND", ORDER_ID + ":A1"));

        int duplicate = pointsService.refundPointsForOrder(
                USER_ID, ORDER_ID, new BigDecimal("0.5"), "A1");
        assertEquals(0, duplicate, "同一售后单重复请求必须幂等");
        assertEquals(100, availablePoints());
        assertEquals(1, countPayments(3));
        assertEquals(1, countRecords("ORDER_REFUND", ORDER_ID + ":A1"));

        int secondKey = pointsService.refundPointsForOrder(
                USER_ID, ORDER_ID, BigDecimal.ONE, "A2");
        assertEquals(50, secondKey, "剩余可退 50，比例 1.0 也只能退 50");
        assertEquals(150, availablePoints());
        assertEquals(150, totalPoints());
        assertEquals(2, countPayments(3));
        assertEquals(100, sumPaymentPoints(3));
        assertEquals(1, countRecords("ORDER_REFUND", ORDER_ID + ":A2"));

        int thirdKey = pointsService.refundPointsForOrder(
                USER_ID, ORDER_ID, BigDecimal.ONE, "A3");
        assertEquals(0, thirdKey, "全部退完后新售后单也不能超退");
        assertEquals(150, availablePoints());
        assertEquals(2, countPayments(3));
        assertEquals(0, countRecords("ORDER_REFUND", ORDER_ID + ":A3"));
    }

    @Test
    @DisplayName("支付后消费冻结积分：重复调用只扣一次，消费后不可再解冻")
    void consumeFrozenPoints_idempotent_andBlocksLaterUnfreeze() {
        insertUserPoints(100, 0, 100, 100, 0);
        insertPayment(100, "10.00", 1);

        pointsService.consumeFrozenPointsForOrder(USER_ID, ORDER_ID);
        assertEquals(0, frozenPoints());
        assertEquals(0, totalPoints());
        assertEquals(0, availablePoints());
        assertEquals(100, totalSpentPoints());
        assertEquals(1, countPayments(2));
        assertEquals(100, sumPaymentPoints(2));
        assertEquals(1, countRecords("ORDER_DEDUCT", String.valueOf(ORDER_ID)));

        // 补偿重试：净冻结已为 0，不得再次扣减
        pointsService.consumeFrozenPointsForOrder(USER_ID, ORDER_ID);
        assertEquals(0, frozenPoints());
        assertEquals(0, totalPoints());
        assertEquals(100, totalSpentPoints(), "重复消费不能累加 total_spent");
        assertEquals(1, countPayments(2));
        assertEquals(1, countRecords("ORDER_DEDUCT", String.valueOf(ORDER_ID)));

        // 已消费的订单再走取消解冻：净冻结 100-100=0，应跳过
        pointsService.unfreezePointsForOrder(USER_ID, ORDER_ID);
        assertEquals(0, availablePoints());
        assertEquals(0, frozenPoints());
        assertEquals(0, countPayments(4), "已消费订单不应再写解冻记录");
    }

    @Test
    @DisplayName("取消解冻积分：重复调用只解冻一次")
    void unfreezePoints_repeated_isIdempotent() {
        insertUserPoints(100, 0, 100, 100, 0);
        insertPayment(100, "10.00", 1);

        pointsService.unfreezePointsForOrder(USER_ID, ORDER_ID);
        assertEquals(100, availablePoints());
        assertEquals(0, frozenPoints());
        assertEquals(100, totalPoints());
        assertEquals(1, countPayments(4));

        pointsService.unfreezePointsForOrder(USER_ID, ORDER_ID);
        assertEquals(100, availablePoints(), "重复解冻不能二次增加可用积分");
        assertEquals(0, frozenPoints());
        assertEquals(1, countPayments(4));
        assertEquals(0, countPayments(2));
    }
}
