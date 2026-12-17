package com.stellar.dto;

import io.swagger.annotations.ApiModel;
import io.swagger.annotations.ApiModelProperty;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.io.Serializable;

@Data
@ApiModel(description = "员工修改请求")
public class EmployeeUpdateDTO implements Serializable {

    @ApiModelProperty(value = "员工ID", required = true, example = "1")
    @NotNull(message = "员工ID不能为空")
    private Long id;

    @ApiModelProperty(value = "姓名", example = "张三")
    @Size(max = 32, message = "姓名长度不能超过32个字符")
    private String name;

    @ApiModelProperty(value = "密码（明文，不传则不修改）", example = "123456")
    @Size(max = 64, message = "密码长度不能超过64个字符")
    @Pattern(regexp = "^(|(?s:.{6,64}))$", message = "密码长度需为6-64位")
    private String password;

    @ApiModelProperty(value = "手机号", example = "13800138000")
    @Size(max = 11, message = "手机号长度不能超过11个字符")
    private String phone;

    @ApiModelProperty(value = "性别：0保密 1男 2女", example = "1")
    @Min(value = 0, message = "性别取值只能为0/1/2")
    @Max(value = 2, message = "性别取值只能为0/1/2")
    private Integer sex;

    @ApiModelProperty(value = "身份证号", example = "110101199001011234")
    @Size(max = 18, message = "身份证号长度不能超过18个字符")
    private String idNumber;

    @ApiModelProperty(value = "头像URL", example = "https://example.com/avatar.jpg")
    @Size(max = 255, message = "头像地址长度不能超过255个字符")
    private String avatar;

    @ApiModelProperty(value = "状态：1启用 0禁用", example = "1")
    @Min(value = 0, message = "状态取值只能为0或1")
    @Max(value = 1, message = "状态取值只能为0或1")
    private Integer status;

    @ApiModelProperty(value = "角色：1超级管理员 2运营 3客服 4财务", example = "2")
    @Min(value = 1, message = "角色取值只能为1-4")
    @Max(value = 4, message = "角色取值只能为1-4")
    private Integer role;
}