package com.stellar.service.impl;

import com.stellar.entity.PointsProduct;
import com.stellar.entity.PointsRecord;
import com.stellar.entity.UserPoints;
import com.stellar.vo.PointsProductVO;
import com.stellar.vo.PointsRecordVO;
import com.stellar.vo.UserPointsVO;

import java.time.format.DateTimeFormatter;

/** 积分模块 VO 转换。 */
final class PointsVoConverter {

    private static final int POINTS_EXCHANGE_RATE = 100;
    private static final String[] RECORD_TYPE_TEXT = {"", "获得", "消费", "过期", "调整"};
    private static final DateTimeFormatter TIME_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

    private PointsVoConverter() {
    }

    static UserPointsVO toVO(UserPoints up) {
        if (up == null) return null;
        return UserPointsVO.builder()
                .id(up.getId())
                .totalPoints(up.getTotalPoints() != null ? up.getTotalPoints() : 0)
                .availablePoints(up.getAvailablePoints() != null ? up.getAvailablePoints() : 0)
                .frozenPoints(up.getFrozenPoints() != null ? up.getFrozenPoints() : 0)
                .totalEarned(up.getTotalEarned() != null ? up.getTotalEarned() : 0)
                .totalSpent(up.getTotalSpent() != null ? up.getTotalSpent() : 0)
                .exchangeRate(POINTS_EXCHANGE_RATE)
                .build();
    }

    static PointsRecordVO toRecordVO(PointsRecord r) {
        String typeText = (r.getType() != null && r.getType() >= 1 && r.getType() <= 4)
                ? RECORD_TYPE_TEXT[r.getType()] : "未知";
        return PointsRecordVO.builder()
                .id(r.getId())
                .type(r.getType())
                .typeText(typeText)
                .points(r.getPoints())
                .balanceAfter(r.getBalanceAfter())
                .bizType(r.getBizType())
                .description(r.getDescription())
                .expiredTime(r.getExpiredTime() != null ? r.getExpiredTime().toString() : null)
                .createTime(r.getCreateTime() != null ? r.getCreateTime().format(TIME_FMT) : null)
                .build();
    }

    static PointsProductVO toProductVO(PointsProduct p) {
        String typeText = "COUPON".equals(p.getProductType()) ? "优惠券" :
                "PHYSICAL".equals(p.getProductType()) ? "实物" : p.getProductType();
        return PointsProductVO.builder()
                .id(p.getId())
                .name(p.getName())
                .productType(p.getProductType())
                .productTypeText(typeText)
                .pointsPrice(p.getPointsPrice())
                .stock(p.getStock())
                .imageUrl(p.getImageUrl())
                .description(p.getDescription())
                .couponId(p.getCouponId())
                .status(p.getStatus())
                .sortOrder(p.getSortOrder())
                .createTime(p.getCreateTime() != null ? p.getCreateTime().format(TIME_FMT) : null)
                .build();
    }
}
