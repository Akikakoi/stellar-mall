package com.stellar.service.impl;

import com.stellar.entity.Coupon;
import com.stellar.entity.MallOrder;
import com.stellar.entity.PointsRecord;
import com.stellar.entity.UserCoupon;
import com.stellar.entity.UserPoints;
import com.stellar.exception.BaseException;
import com.stellar.mapper.CouponMapper;
import com.stellar.mapper.MallOrderMapper;
import com.stellar.mapper.PointsRecordMapper;
import com.stellar.mapper.UserPointsMapper;
import lombok.extern.slf4j.Slf4j;

import java.time.LocalDate;
import java.time.LocalDateTime;

/** 积分账户与流水的基础读写：建户、发放、扣减、兑换发券、订单号兜底。 */
@Slf4j
final class PointsLedgerSupport {

    /** 积分默认过期天数 */
    static final int POINTS_EXPIRE_DAYS = 365;

    private final UserPointsMapper userPointsMapper;
    private final PointsRecordMapper pointsRecordMapper;
    private final MallOrderMapper mallOrderMapper;
    private final CouponMapper couponMapper;

    PointsLedgerSupport(UserPointsMapper userPointsMapper, PointsRecordMapper pointsRecordMapper,
                        MallOrderMapper mallOrderMapper, CouponMapper couponMapper) {
        this.userPointsMapper = userPointsMapper;
        this.pointsRecordMapper = pointsRecordMapper;
        this.mallOrderMapper = mallOrderMapper;
        this.couponMapper = couponMapper;
    }

    /** 安全获取订单号，失败返回 "订单#id"（仅影响展示文案，非资损点，debug 级即可）。 */
    String getOrderNo(Long orderId) {
        try {
            MallOrder order = mallOrderMapper.getById(orderId);
            if (order != null && order.getOrderNo() != null) return order.getOrderNo();
        } catch (Exception e) {
            log.debug("[PointsService] 查询订单号失败，使用兜底展示名: orderId={}, err={}", orderId, e.getMessage());
        }
        return "订单#" + orderId;
    }

    UserPoints ensureUserPoints(Long userId) {
        UserPoints up = userPointsMapper.getByUserId(userId);
        if (up == null) {
            up = UserPoints.builder()
                    .userId(userId)
                    .totalPoints(0)
                    .availablePoints(0)
                    .frozenPoints(0)
                    .totalEarned(0)
                    .totalSpent(0)
                    .version(0)
                    .createTime(LocalDateTime.now())
                    .updateTime(LocalDateTime.now())
                    .build();
            userPointsMapper.insert(up);
            up = userPointsMapper.getByUserId(userId);
        }
        return up;
    }

    /** 发放积分 */
    void addUserPoints(Long userId, int points, String bizType, String bizId, String description) {
        UserPoints up = ensureUserPoints(userId);
        int result = userPointsMapper.addPointsAtomic(userId, points);
        if (result == 0) {
            throw new BaseException("积分变动失败，请稍后重试");
        }

        userPointsMapper.addTotalEarned(userId, points);

        up = userPointsMapper.getByUserId(userId);
        LocalDate expiredTime = LocalDate.now().plusDays(POINTS_EXPIRE_DAYS);

        PointsRecord record = PointsRecord.builder()
                .userId(userId)
                .type(1)
                .points(points)
                .balanceAfter(up.getAvailablePoints())
                .bizType(bizType)
                .bizId(bizId)
                .description(description)
                .expiredTime(expiredTime)
                .createTime(LocalDateTime.now())
                .build();
        pointsRecordMapper.insert(record);
    }

    /** 扣减积分 */
    void deductUserPoints(Long userId, int points, String bizType, String bizId, String description) {
        UserPoints up = ensureUserPoints(userId);
        if (up.getAvailablePoints() < points) {
            throw new BaseException("积分不足");
        }

        int result = userPointsMapper.deductPointsAtomic(userId, points);
        if (result == 0) {
            throw new BaseException("积分扣减失败，请稍后重试");
        }

        userPointsMapper.addTotalSpent(userId, points);

        up = userPointsMapper.getByUserId(userId);
        PointsRecord record = PointsRecord.builder()
                .userId(userId)
                .type(2)
                .points(-points)
                .balanceAfter(up.getAvailablePoints())
                .bizType(bizType)
                .bizId(bizId)
                .description(description)
                .createTime(LocalDateTime.now())
                .build();
        pointsRecordMapper.insert(record);
    }

    /** 发放优惠券 */
    Long grantCoupon(Long userId, Long couponId) {
        Coupon coupon = couponMapper.getCouponById(couponId);
        if (coupon == null || coupon.getStatus() != 1) {
            throw new BaseException("关联优惠券不可用");
        }
        if (coupon.getReceivedCount() >= coupon.getTotalCount()) {
            throw new BaseException("关联优惠券已领完");
        }

        couponMapper.incrReceivedCount(couponId);

        UserCoupon uc = new UserCoupon();
        uc.setUserId(userId);
        uc.setCouponId(couponId);
        uc.setStatus(1);
        uc.setCreateTime(LocalDateTime.now());
        uc.setCreateUser(userId);
        uc.setUpdateTime(LocalDateTime.now());
        uc.setUpdateUser(userId);
        couponMapper.insertUserCoupon(uc);

        log.info("[PointsService] 积分兑换发放优惠券，用户 {} couponId {}", userId, couponId);
        return uc.getId();
    }
}
