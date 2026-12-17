package com.stellar.dto;

import io.swagger.annotations.ApiModel;
import io.swagger.annotations.ApiModelProperty;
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

/**
 * C 端提交商品评价请求 DTO（仅暴露客户端可填写字段，防止 userId/status/reply 等被越权覆盖）。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
@ApiModel(description = "提交评价请求")
public class ReviewSubmitDTO implements Serializable {

    @ApiModelProperty(value = "SPU ID", required = true)
    @NotNull(message = "SPU ID不能为空")
    private Long spuId;

    @ApiModelProperty("SKU ID（可选，兼容旧客户端）")
    private Long skuId;

    @ApiModelProperty("订单 ID（可选，兼容旧客户端）")
    private Long orderId;

    @ApiModelProperty("订单号（可选）")
    @Size(max = 50, message = "订单号长度不能超过50个字符")
    private String orderNo;

    @ApiModelProperty(value = "评分 1-5", required = true)
    @NotNull(message = "评分不能为空")
    @Min(value = 1, message = "评分只能在1-5之间")
    @Max(value = 5, message = "评分只能在1-5之间")
    private Integer rating;

    @ApiModelProperty(value = "评价内容", required = true)
    @NotBlank(message = "评价内容不能为空")
    @Size(max = 2000, message = "评价内容长度不能超过2000个字符")
    private String content;

    @ApiModelProperty("评价图片（逗号分隔 URL）")
    @Size(max = 1000, message = "评价图片地址长度不能超过1000个字符")
    private String pics;
}
