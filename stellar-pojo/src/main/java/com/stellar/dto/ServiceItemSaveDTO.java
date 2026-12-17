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
 * 管理端保障服务新增/更新请求 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class ServiceItemSaveDTO implements Serializable {

    /** 服务 ID（更新时必填，新增时忽略） */
    private Long id;

    /** 业务标识（创建时必填，更新时忽略） */
    @Size(max = 64, message = "服务标识长度不能超过64个字符")
    @Pattern(regexp = "^[a-z][a-z0-9_]*$", message = "服务标识需以小写字母开头，仅含小写字母/数字/下划线")
    private String code;

    @NotBlank(message = "服务名称不能为空")
    @Size(max = 128, message = "服务名称长度不能超过128个字符")
    private String title;

    @NotNull(message = "服务价格不能为空")
    @DecimalMin(value = "0", message = "服务价格不能为负数")
    @Digits(integer = 8, fraction = 2, message = "服务价格格式不正确")
    private BigDecimal price;

    @Size(max = 255, message = "服务说明长度不能超过255个字符")
    private String description;

    @Min(value = 0, message = "状态取值只能为0或1")
    @Max(value = 1, message = "状态取值只能为0或1")
    private Integer status;
}
