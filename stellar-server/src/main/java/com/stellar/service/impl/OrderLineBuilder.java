package com.stellar.service.impl;

import com.stellar.constant.MessageConstant;
import com.stellar.dto.OrderSubmitDTO;
import com.stellar.entity.Cart;
import com.stellar.entity.Sku;
import com.stellar.entity.Spu;
import com.stellar.exception.BaseException;
import com.stellar.mapper.SkuMapper;
import com.stellar.mapper.SpuMapper;
import com.stellar.mapper.SpuServiceMapper;
import com.stellar.service.ServiceFeeResolver;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;

/** 从购物车或直购商品项构建订单行（批量查询 SKU/SPU、校验库存与权威重算服务费）。 */
final class OrderLineBuilder {

    private final SkuMapper skuMapper;
    private final SpuMapper spuMapper;
    private final SpuServiceMapper spuServiceMapper;

    OrderLineBuilder(SkuMapper skuMapper, SpuMapper spuMapper, SpuServiceMapper spuServiceMapper) {
        this.skuMapper = skuMapper;
        this.spuMapper = spuMapper;
        this.spuServiceMapper = spuServiceMapper;
    }

    List<OrderLine> buildLinesFromCarts(List<Cart> carts) {
        // 批量查询 SKU，消除逐条 getById 的 N+1 读
        List<Long> skuIds = carts.stream()
                .map(Cart::getSkuId).filter(Objects::nonNull).distinct().collect(Collectors.toList());
        Map<Long, Sku> skuMap = loadSkusByIds(skuIds);
        // 批量查询 SPU（取自 cart.spuId）
        List<Long> spuIds = carts.stream()
                .map(Cart::getSpuId).filter(Objects::nonNull).distinct().collect(Collectors.toList());
        Map<Long, Spu> spuMap = loadSpusByIds(spuIds);

        List<OrderLine> lines = new ArrayList<>(carts.size());
        for (Cart c : carts) {
            Sku sku = skuMap.get(c.getSkuId());
            if (sku == null) throw new BaseException(MessageConstant.SKU_NOT_FOUND);
            if (sku.getStatus() == null || sku.getStatus() != 1) {
                throw new BaseException("商品「" + sku.getName() + "」已停售，无法下单，请从购物车移除后重试");
            }
            int qty = c.getQty() == null ? 1 : c.getQty();
            if (qty < 1) {
                throw new BaseException(MessageConstant.ILLEGAL_PARAMETER + "（购买数量必须大于 0）");
            }
            checkStock(sku, qty);
            Spu spu = c.getSpuId() == null ? null : spuMap.get(c.getSpuId());
            // 保障服务费权威重算：以服务表价格为准（不信任前端金额），快照 JSON 用库内数据重建；
            // 购物车 extraAmount 为单价口径，行金额 = 单价 × 数量
            ServiceFeeResolver.Resolved svc = ServiceFeeResolver.resolve(
                    spuServiceMapper, sku.getSpuId(), c.getServiceInfo());
            BigDecimal lineExtra = svc.unitExtra().multiply(BigDecimal.valueOf(qty));
            lines.add(buildLine(c, sku, spu, qty, lineExtra, svc.snapshotJson()));
        }
        return lines;
    }

    List<OrderLine> buildLinesFromItems(List<OrderSubmitDTO.OrderItemDTO> items) {
        List<Long> skuIds = items.stream()
                .map(OrderSubmitDTO.OrderItemDTO::getSkuId).filter(Objects::nonNull).distinct().collect(Collectors.toList());
        Map<Long, Sku> skuMap = loadSkusByIds(skuIds);
        // SPU 取自 sku.spuId
        List<Long> spuIds = skuMap.values().stream()
                .map(Sku::getSpuId).filter(Objects::nonNull).distinct().collect(Collectors.toList());
        Map<Long, Spu> spuMap = loadSpusByIds(spuIds);

        List<OrderLine> lines = new ArrayList<>(items.size());
        for (OrderSubmitDTO.OrderItemDTO item : items) {
            if (item.getSkuId() == null) {
                throw new BaseException(MessageConstant.ILLEGAL_PARAMETER);
            }
            Sku sku = skuMap.get(item.getSkuId());
            if (sku == null) throw new BaseException(MessageConstant.SKU_NOT_FOUND);
            if (sku.getStatus() == null || sku.getStatus() != 1) {
                throw new BaseException("商品「" + sku.getName() + "」已停售，无法下单");
            }
            int qty = item.getQuantity() == null ? 1 : item.getQuantity();
            if (qty < 1) {
                throw new BaseException(MessageConstant.ILLEGAL_PARAMETER + "（购买数量必须大于 0）");
            }
            checkStock(sku, qty);
            // 保障服务费权威重算：以服务表价格为准（不信任前端 extraAmount），行金额 = 单价 × 数量；
            // 前端直购链路传的 extraAmount 已乘过数量，此处忽略并按单价口径重算
            Spu spu = sku.getSpuId() == null ? null : spuMap.get(sku.getSpuId());
            ServiceFeeResolver.Resolved svc = ServiceFeeResolver.resolve(
                    spuServiceMapper, sku.getSpuId(), item.getServiceInfo());
            BigDecimal lineExtra = svc.unitExtra().multiply(BigDecimal.valueOf(qty));
            lines.add(buildLine(null, sku, spu, qty, lineExtra, svc.snapshotJson()));
        }
        return lines;
    }

    /** 批量查 SKU 并按 id 索引，空入参返回空 Map。 */
    private Map<Long, Sku> loadSkusByIds(List<Long> ids) {
        if (ids == null || ids.isEmpty()) return Collections.emptyMap();
        List<Sku> skus = skuMapper.listByIds(ids);
        if (skus == null) return Collections.emptyMap();
        return skus.stream().collect(Collectors.toMap(Sku::getId, s -> s, (a, b) -> a));
    }

    /** 批量查 SPU 并按 id 索引，空入参返回空 Map。 */
    private Map<Long, Spu> loadSpusByIds(List<Long> ids) {
        if (ids == null || ids.isEmpty()) return Collections.emptyMap();
        List<Spu> spus = spuMapper.listByIds(ids);
        if (spus == null) return Collections.emptyMap();
        return spus.stream().collect(Collectors.toMap(Spu::getId, s -> s, (a, b) -> a));
    }

    private void checkStock(Sku sku, int qty) {
        int stock = sku.getStock() == null ? 0 : sku.getStock();
        if (stock < qty) {
            throw new BaseException(MessageConstant.STOCK_NOT_ENOUGH
                    + " (skuId=" + sku.getId() + ", stock=" + stock + ", need=" + qty + ")");
        }
    }

    private OrderLine buildLine(Cart cart, Sku sku, Spu spu, int qty, BigDecimal extraAmount, String serviceInfo) {
        BigDecimal price = sku.getPrice() == null ? BigDecimal.ZERO : sku.getPrice();
        BigDecimal subtotal = price.multiply(BigDecimal.valueOf(qty));
        return new OrderLine(cart, sku, spu, qty, price, subtotal, extraAmount, serviceInfo);
    }
}
