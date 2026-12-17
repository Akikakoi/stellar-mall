package com.stellar.dto;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.io.Serializable;
import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 管理端优惠券创建/更新请求 DTO（防止 receivedCount/usedCount/createUser 等内部字段被直接写入）。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CouponSaveDTO implements Serializable {

    /** 优惠券 ID（更新时必填，创建时忽略） */
    private Long id;

    @NotBlank(message = "优惠券名称不能为空")
    @Size(max = 100, message = "优惠券名称长度不能超过100个字符")
    private String name;

    /** 1=满减券 2=折扣券 */
    @NotNull(message = "优惠券类型不能为空")
    @Min(value = 1, message = "优惠券类型不正确")
    @Max(value = 2, message = "优惠券类型不正确")
    private Integer type;

    /** 使用门槛（满多少可用） */
    @NotNull(message = "使用门槛不能为空")
    @DecimalMin(value = "0", message = "使用门槛不能为负数")
    @Digits(integer = 8, fraction = 2, message = "使用门槛格式不正确")
    private BigDecimal conditionAmount;

    /** 满减金额 / 折扣比例（0.85=85折） */
    @NotNull(message = "优惠金额不能为空")
    @DecimalMin(value = "0.01", message = "优惠金额必须大于0")
    @Digits(integer = 8, fraction = 2, message = "优惠金额格式不正确")
    private BigDecimal discountAmount;

    @NotNull(message = "发放总量不能为空")
    @Min(value = 1, message = "发放总量必须大于0")
    @Max(value = 10000000, message = "发放总量不能超过10000000")
    private Integer totalCount;

    @NotNull(message = "每人限领数量不能为空")
    @Min(value = 1, message = "每人限领数量必须大于0")
    @Max(value = 99, message = "每人限领数量不能超过99")
    private Integer perUserLimit;

    @NotNull(message = "开始时间不能为空")
    private LocalDateTime startTime;

    @NotNull(message = "结束时间不能为空")
    private LocalDateTime endTime;

    @Min(value = 0, message = "状态取值只能为0或1")
    @Max(value = 1, message = "状态取值只能为0或1")
    private Integer status;

    @AssertTrue(message = "结束时间必须晚于开始时间")
    public boolean isTimeRangeValid() {
        return startTime == null || endTime == null || endTime.isAfter(startTime);
    }

    @AssertTrue(message = "折扣券的折扣比例必须小于1")
    public boolean isDiscountRatioValid() {
        return type == null || type != 2 || discountAmount == null
                || discountAmount.compareTo(BigDecimal.ONE) < 0;
    }
}
