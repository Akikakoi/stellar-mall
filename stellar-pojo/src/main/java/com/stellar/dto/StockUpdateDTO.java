package com.stellar.dto;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.io.Serializable;

/**
 * 管理端单 SKU 库存调整请求 DTO。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class StockUpdateDTO implements Serializable {

    @NotNull(message = "不能为空")
    private Long skuId;

    /** 库存增量（正数入库，负数出库；不传则只改预警库存） */
    @Min(value = -1000000, message = "库存调整量不能小于-1000000")
    @Max(value = 1000000, message = "库存调整量不能超过1000000")
    private Integer delta;

    /** 预警库存阈值（不传则不修改） */
    @Min(value = 0, message = "预警库存不能为负数")
    @Max(value = 1000000, message = "预警库存不能超过1000000")
    private Integer warnStock;

    @Size(max = 255, message = "备注长度不能超过255个字符")
    private String remark;
}
