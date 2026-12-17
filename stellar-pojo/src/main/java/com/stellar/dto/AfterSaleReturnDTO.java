package com.stellar.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 用户提交退货物流 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class AfterSaleReturnDTO {

    /** 售后单 ID */
    @NotNull(message = "售后单ID不能为空")
    private Long id;
    /** 退货快递单号 */
    @NotBlank(message = "退货快递单号不能为空")
    @Size(max = 128, message = "退货快递单号长度不能超过128个字符")
    private String returnTracking;
}
