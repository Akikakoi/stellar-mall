package com.stellar.dto;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.math.BigDecimal;

/**
 * 售后申请提交 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class AfterSaleSubmitDTO {

    /** 订单 ID */
    @NotNull(message = "订单ID不能为空")
    private Long orderId;
    /** 申请售后的 SKU ID */
    @NotNull(message = "SKU ID不能为空")
    private Long skuId;
    /** 售后类型：1 仅退款，2 退货退款，3 换货 */
    @NotNull(message = "售后类型不能为空")
    @Min(value = 1, message = "售后类型不正确")
    @Max(value = 3, message = "售后类型不正确")
    private Integer type;
    /** 申请原因 */
    @Size(max = 255, message = "申请原因长度不能超过255个字符")
    private String reason;
    /** 详细描述 */
    @Size(max = 1000, message = "详细描述长度不能超过1000个字符")
    private String detail;
    /** 退款金额 */
    private BigDecimal amount;
    /** 凭证图片 JSON */
    @Size(max = 2000, message = "凭证图片长度不能超过2000个字符")
    private String images;
}
