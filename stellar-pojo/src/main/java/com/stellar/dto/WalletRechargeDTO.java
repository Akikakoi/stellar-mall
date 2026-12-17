package com.stellar.dto;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.math.BigDecimal;

/**
 * 钱包充值请求 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class WalletRechargeDTO {
    /** 充值金额 */
    @NotNull(message = "充值金额不能为空")
    @DecimalMin(value = "0.01", message = "充值金额不能小于0.01元")
    @DecimalMax(value = "999999.99", message = "充值金额超出上限")
    @Digits(integer = 9, fraction = 2, message = "充值金额最多保留两位小数")
    private BigDecimal amount;
    /** 充值渠道：WECHAT / ALIPAY（均为模拟渠道，不接入真实支付） */
    @Size(max = 16, message = "充值渠道长度不能超过16个字符")
    @Pattern(regexp = "(?i)^(WECHAT|ALIPAY)?$", message = "充值渠道仅支持 WECHAT / ALIPAY")
    private String channel;
}
