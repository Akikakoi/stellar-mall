package com.stellar.entity;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.io.Serializable;
import java.time.LocalDateTime;

/**
 * 销量调整幂等台账（stellar_sales_ledger）。
 * 每次对 stellar_spu.sale_count 的加减先在同一事务内写台账，
 * 唯一键 biz_key 保证重试/补偿不会重复累加或重复回减。
 */
@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class SalesLedger implements Serializable {

    public static final String OP_INCR = "INCR";
    public static final String OP_DECR = "DECR";

    private Long id;

    /** 幂等键：INCR:orderId:itemId:spuId / DECR:orderId:itemId:skuId:spuId */
    private String bizKey;

    /** INCR / DECR */
    private String opType;

    private Long orderId;

    private Long spuId;

    private Integer qty;

    private LocalDateTime createTime;
}
