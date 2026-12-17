package com.stellar.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/**
 * 管理员调整积分 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class PointsAdjustDTO {

    @NotNull(message = "用户ID不能为空")
    private Long userId;

    @NotNull(message = "积分数不能为空")
    @Min(value = 0, message = "积分数不能为负数")
    @Max(value = 99999, message = "积分数不能超过99999")
    private Integer points;

    /** 调整说明 */
    @Size(max = 150, message = "调整说明长度不能超过150个字符")
    private String description;
}
