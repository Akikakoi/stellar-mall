package com.stellar.dto;

import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.io.Serializable;
import java.math.BigDecimal;

/**
 * 管理端积分规则保存/更新请求 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class PointsRuleSaveDTO implements Serializable {

    /** 规则 ID（更新时必填，新增时忽略） */
    private Long id;

    @NotBlank(message = "规则类型不能为空")
    @Size(max = 50, message = "规则类型长度不能超过50个字符")
    @Pattern(regexp = "^(ORDER|CHECKIN|REVIEW)$", message = "规则类型仅支持 ORDER/CHECKIN/REVIEW")
    private String ruleType;

    @NotBlank(message = "规则名称不能为空")
    @Size(max = 100, message = "规则名称长度不能超过100个字符")
    private String ruleName;

    @NotNull(message = "单次获得积分数不能为空")
    @Min(value = 1, message = "单次获得积分数必须大于0")
    @Max(value = 9999, message = "单次获得积分数不能超过9999")
    private Integer earnPoints;

    @DecimalMin(value = "0", message = "条件值不能为负数")
    @Digits(integer = 8, fraction = 2, message = "条件值格式不正确")
    private BigDecimal conditionValue;

    @Min(value = 1, message = "每日上限必须大于0")
    @Max(value = 999, message = "每日上限不能超过999")
    private Integer maxPerDay;

    @Min(value = 1, message = "每单上限必须大于0")
    @Max(value = 9999, message = "每单上限不能超过9999")
    private Integer maxPerOrder;

    @Min(value = 0, message = "状态取值只能为0或1")
    @Max(value = 1, message = "状态取值只能为0或1")
    private Integer status;

    @Size(max = 500, message = "规则描述长度不能超过500个字符")
    private String description;

    public com.stellar.entity.PointsRule toEntity() {
        return com.stellar.entity.PointsRule.builder()
                .id(id)
                .ruleType(ruleType)
                .ruleName(ruleName)
                .earnPoints(earnPoints)
                .conditionValue(conditionValue)
                .maxPerDay(maxPerDay)
                .maxPerOrder(maxPerOrder)
                .status(status != null ? status : (id == null ? 1 : null))
                .description(description)
                .build();
    }
}
