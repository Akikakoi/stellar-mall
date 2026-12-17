package com.stellar.dto;

import lombok.Data;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

/**
 * 首页模块保存/更新 DTO
 */
@Data
public class HomeModuleSaveDTO {

    private Long id;

    @NotBlank(message = "模块类型不能为空")
    @Size(max = 32, message = "模块类型长度不能超过32个字符")
    private String type;

    @Size(max = 100, message = "模块标题长度不能超过100个字符")
    private String title;

    /** 模块配置 JSON */
    @Size(max = 65535, message = "模块配置过长")
    private String config;

    @NotNull(message = "排序值不能为空")
    @Min(value = 0, message = "排序值不能为负数")
    @Max(value = 999999, message = "排序值过大")
    private Integer sortOrder;

    @Min(value = 0, message = "状态取值只能为0或1")
    @Max(value = 1, message = "状态取值只能为0或1")
    private Integer status;
}
