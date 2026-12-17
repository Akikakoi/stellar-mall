package com.stellar.dto;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

/**
 * 售后审核 DTO（管理端审批）。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class AfterSaleAuditDTO {

    /** 售后单 ID */
    @NotNull(message = "售后单ID不能为空")
    private Long id;
    /** 审核结果：true 通过，false 拒绝 */
    @NotNull(message = "审核结果不能为空")
    private Boolean approved;
    /** 审核备注 */
    @Size(max = 255, message = "审核备注长度不能超过255个字符")
    private String remark;
}
