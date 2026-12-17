package com.stellar.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/**
 * 积分商城商品保存/更新 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class PointsProductSaveDTO {

    private Long id;

    @NotBlank(message = "商品名称不能为空")
    @Size(max = 200, message = "商品名称长度不能超过200个字符")
    private String name;

    @NotBlank(message = "商品类型不能为空")
    @Size(max = 50, message = "商品类型长度不能超过50个字符")
    private String productType;

    @NotNull(message = "所需积分不能为空")
    @Min(value = 1, message = "所需积分必须大于0")
    @Max(value = 99999, message = "所需积分不能超过99999")
    private Integer pointsPrice;

    @Min(value = 0, message = "库存不能为负数")
    @Max(value = 99999, message = "库存不能超过99999")
    private Integer stock;

    @Size(max = 500, message = "图片地址长度不能超过500个字符")
    private String imageUrl;

    @Size(max = 1000, message = "商品描述长度不能超过1000个字符")
    private String description;

    @Min(value = 1, message = "优惠券ID必须为正数")
    private Long couponId;

    @Min(value = 0, message = "状态取值只能为0或1")
    @Max(value = 1, message = "状态取值只能为0或1")
    private Integer status;

    @Min(value = 0, message = "排序值不能为负数")
    @Max(value = 999, message = "排序值不能超过999")
    private Integer sortOrder;
}
