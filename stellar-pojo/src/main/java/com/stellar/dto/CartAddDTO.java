package com.stellar.dto;

import io.swagger.annotations.ApiModel;
import io.swagger.annotations.ApiModelProperty;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.io.Serializable;
import java.math.BigDecimal;

/**
 * 添加购物车请求 DTO。
 */
@Data
@ApiModel(description = "添加购物车请求")
public class CartAddDTO implements Serializable {

    @ApiModelProperty(value = "SKU ID", required = true)
    @NotNull(message = "SKU ID不能为空")
    private Long skuId;

    @ApiModelProperty("数量，默认 1")
    @Min(value = 1, message = "数量不能小于1")
    @Max(value = 9999, message = "数量不能超过9999")
    private Integer qty;

    @ApiModelProperty("保障服务费（单个商品口径，未乘数量）")
    @DecimalMin(value = "0", message = "保障服务费不能为负数")
    @Digits(integer = 8, fraction = 2, message = "保障服务费格式不正确")
    private BigDecimal extraAmount;

    @ApiModelProperty("保障服务信息（JSON 数组），如 [{\"id\":\"screen_insurance\",\"title\":\"碎屏险 · 1年\",\"price\":99}]")
    @Size(max = 1000, message = "保障服务信息长度不能超过1000个字符")
    private String serviceInfo;
}
