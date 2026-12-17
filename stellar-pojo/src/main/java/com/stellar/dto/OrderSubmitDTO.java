package com.stellar.dto;

import io.swagger.annotations.ApiModel;
import io.swagger.annotations.ApiModelProperty;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.io.Serializable;
import java.util.List;

/**
 * C 端提交订单 DTO。
 */
@Data
@NoArgsConstructor
@AllArgsConstructor
@ApiModel(description = "提交订单请求")
public class OrderSubmitDTO implements Serializable {

    @ApiModelProperty(value = "收货地址（文本快照）", required = true, example = "上海市浦东新区XX路XX号")
    @NotBlank(message = "收货地址不能为空")
    @Size(max = 500, message = "收货地址长度不能超过500个字符")
    private String address;

    @ApiModelProperty(value = "收货人姓名（快照）", example = "张三")
    @Size(max = 50, message = "收货人姓名长度不能超过50个字符")
    private String consignee;

    @ApiModelProperty(value = "收货人联系电话（快照）", example = "13800138000")
    @Size(max = 20, message = "联系电话长度不能超过20个字符")
    private String phone;

    @ApiModelProperty("支付方式：1模拟微信 2模拟支付宝 3模拟银行卡 4站内钱包")
    @Min(value = 1, message = "支付方式不正确")
    @Max(value = 4, message = "支付方式不正确")
    private Integer payMethod;

    @ApiModelProperty("备注")
    @Size(max = 255, message = "备注长度不能超过255个字符")
    private String remark;

    @ApiModelProperty("用户优惠券ID，使用优惠券时传入")
    private Long userCouponId;

    @ApiModelProperty("优惠券抵扣金额")
    @DecimalMin(value = "0", message = "优惠券抵扣金额不能为负数")
    @Digits(integer = 10, fraction = 2, message = "优惠券抵扣金额格式不正确")
    private java.math.BigDecimal discountAmount;

    @ApiModelProperty("订单商品列表（前端直传模式，不传则从购物车查询）")
    @Size(max = 100, message = "订单商品项不能超过100个")
    private List<@NotNull(message = "订单商品项不能为空") @Valid OrderItemDTO> items;

    @ApiModelProperty("是否使用积分抵扣")
    private Boolean usePoints;

    @ApiModelProperty("用户请求的积分抵扣金额（元），后端会校验并计算实际可抵扣积分数")
    @DecimalMin(value = "0", message = "积分抵扣金额不能为负数")
    @Digits(integer = 8, fraction = 2, message = "积分抵扣金额格式不正确")
    private java.math.BigDecimal pointsAmount;

    @ApiModelProperty("是否同时清空购物车中已勾选的商品：true=清空（购物车下单），false=保留（立即购买），默认 true")
    private Boolean clearCart;

    @Data
    @NoArgsConstructor
    @AllArgsConstructor
    @ApiModel(description = "订单商品项")
    public static class OrderItemDTO implements Serializable {
        @ApiModelProperty("SKU ID")
        @NotNull(message = "SKU ID不能为空")
        private Long skuId;

        @ApiModelProperty("数量")
        @Min(value = 1, message = "商品数量不能小于1")
        @Max(value = 9999, message = "商品数量不能超过9999")
        private Integer quantity;

        @ApiModelProperty("价格（用于校验）")
        @DecimalMin(value = "0", message = "商品价格不能为负数")
        @Digits(integer = 8, fraction = 2, message = "商品价格格式不正确")
        private java.math.BigDecimal price;

        @ApiModelProperty("额外费用（保障服务等），单位元")
        @DecimalMin(value = "0", message = "额外费用不能为负数")
        @Digits(integer = 10, fraction = 2, message = "额外费用格式不正确")
        private java.math.BigDecimal extraAmount;

        @ApiModelProperty("保障服务信息（JSON 数组），如 [{\"id\":\"screen_insurance\",\"title\":\"碎屏险 · 1年\",\"price\":99}]")
        @Size(max = 1000, message = "保障服务信息长度不能超过1000个字符")
        private String serviceInfo;
    }
}
