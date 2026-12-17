package com.stellar.service;

public interface SalesCountService {

    /**
     * 幂等累加销量：先写台账（唯一键防重），再原子更新 SPU 销量。
     *
     * @return true 表示本次实际执行了销量累加；false 表示此前已应用过
     */
    boolean applyIncrement(Long orderId, Long itemId, Long spuId, int qty);

    /**
     * 幂等回减销量：先写台账（唯一键防重），再原子回减 SPU 销量。
     *
     * @return true 表示本次实际执行了销量回减；false 表示此前已应用过
     */
    boolean applyDecrement(Long orderId, Long itemId, Long skuId, Long spuId, int qty);
}
