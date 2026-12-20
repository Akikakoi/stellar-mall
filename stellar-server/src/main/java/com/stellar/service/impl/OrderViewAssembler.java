package com.stellar.service.impl;

import com.stellar.entity.AfterSale;
import com.stellar.entity.MallOrder;
import com.stellar.entity.MallOrderItem;
import com.stellar.entity.Spu;
import com.stellar.mapper.AfterSaleMapper;
import com.stellar.mapper.MallOrderItemMapper;
import com.stellar.mapper.SpuMapper;
import com.stellar.vo.MallOrderItemVO;
import com.stellar.vo.MallOrderVO;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/** 订单列表/详情视图组装：批量加载明细、SPU 主图与已完成售后退款信息。 */
final class OrderViewAssembler {

    private final MallOrderItemMapper mallOrderItemMapper;
    private final SpuMapper spuMapper;
    private final AfterSaleMapper afterSaleMapper;

    OrderViewAssembler(MallOrderItemMapper mallOrderItemMapper, SpuMapper spuMapper,
                       AfterSaleMapper afterSaleMapper) {
        this.mallOrderItemMapper = mallOrderItemMapper;
        this.spuMapper = spuMapper;
        this.afterSaleMapper = afterSaleMapper;
    }

    MallOrderVO getDetailView(MallOrder order) {
        Long orderId = order.getId();
        Map<Long, List<MallOrderItem>> itemMap = loadItemsByOrderIds(Collections.singletonList(orderId));
        List<MallOrderItem> items = itemMap.getOrDefault(orderId, Collections.emptyList());
        Map<Long, String> imageMap = loadSpuMainImages(extractSpuIds(items));
        Map<Long, List<AfterSale>> refundMap = loadCompletedAfterSales(Collections.singletonList(orderId));
        return toOrderVO(order, items, imageMap, refundMap.getOrDefault(orderId, Collections.emptyList()));
    }

    List<MallOrderVO> toOrderVOs(List<MallOrder> orders) {
        if (orders == null || orders.isEmpty()) return Collections.emptyList();
        List<Long> orderIds = orders.stream().map(MallOrder::getId).collect(Collectors.toList());
        Map<Long, List<MallOrderItem>> itemMap = loadItemsByOrderIds(orderIds);
        List<MallOrderItem> allItems = itemMap.values().stream()
                .flatMap(List::stream).collect(Collectors.toList());
        Map<Long, String> imageMap = loadSpuMainImages(extractSpuIds(allItems));
        // 商品级退款标记：批量加载各订单已完成退款的售后单（含退款金额）
        Map<Long, List<AfterSale>> refundMap = loadCompletedAfterSales(orderIds);
        List<MallOrderVO> vos = new ArrayList<>(orders.size());
        for (MallOrder o : orders) {
            vos.add(toOrderVO(o, itemMap.getOrDefault(o.getId(), Collections.emptyList()),
                    imageMap, refundMap.getOrDefault(o.getId(), Collections.emptyList())));
        }
        return vos;
    }

    /** 批量加载已完成退款的售后单，按订单 ID 分组（用于订单明细商品级退款标记）。 */
    private Map<Long, List<AfterSale>> loadCompletedAfterSales(List<Long> orderIds) {
        if (orderIds == null || orderIds.isEmpty()) return Collections.emptyMap();
        List<AfterSale> list = afterSaleMapper.listCompletedByOrders(orderIds);
        if (list == null || list.isEmpty()) return Collections.emptyMap();
        return list.stream().collect(Collectors.groupingBy(AfterSale::getOrderId));
    }

    private Map<Long, List<MallOrderItem>> loadItemsByOrderIds(List<Long> orderIds) {
        if (orderIds == null || orderIds.isEmpty()) return Collections.emptyMap();
        List<MallOrderItem> items = mallOrderItemMapper.listByOrderIds(orderIds);
        if (items == null) return Collections.emptyMap();
        return items.stream().collect(Collectors.groupingBy(MallOrderItem::getOrderId));
    }

    private Set<Long> extractSpuIds(List<MallOrderItem> items) {
        if (items == null) return Collections.emptySet();
        return items.stream()
                .filter(it -> it != null && it.getSpuId() != null)
                .map(MallOrderItem::getSpuId)
                .collect(Collectors.toSet());
    }

    private Map<Long, String> loadSpuMainImages(Set<Long> spuIds) {
        if (spuIds == null || spuIds.isEmpty()) return Collections.emptyMap();
        List<Spu> spus = spuMapper.listByIds(new ArrayList<>(spuIds));
        if (spus == null) return Collections.emptyMap();
        Map<Long, String> map = new HashMap<>(spus.size());
        for (Spu s : spus) {
            if (s != null && s.getId() != null) {
                map.put(s.getId(), s.getMainImage());
            }
        }
        return map;
    }

    private MallOrderVO toOrderVO(MallOrder o, List<MallOrderItem> items,
                                  Map<Long, String> spuImageMap, List<AfterSale> completedAfterSales) {
        // 商品级退款标记：按 SKU 汇总已完成售后退款金额；整单售后单（skuId=null，历史数据）覆盖全部商品
        Map<Long, BigDecimal> refundBySku = new HashMap<>();
        boolean wholeRefunded = false;
        BigDecimal wholeRefundAmount = BigDecimal.ZERO;
        if (completedAfterSales != null) {
            for (AfterSale as : completedAfterSales) {
                BigDecimal amt = as.getAmount() == null ? BigDecimal.ZERO : as.getAmount();
                if (as.getSkuId() == null) {
                    wholeRefunded = true;
                    wholeRefundAmount = wholeRefundAmount.add(amt);
                } else {
                    refundBySku.merge(as.getSkuId(), amt, BigDecimal::add);
                }
            }
        }
        final boolean wholeRef = wholeRefunded;
        final BigDecimal wholeRefund = wholeRefundAmount;
        List<MallOrderItemVO> ivos = items == null ? Collections.emptyList() :
                items.stream().map(it -> {
                    String pic = null;
                    if (it.getSpuId() != null && spuImageMap != null) {
                        pic = spuImageMap.get(it.getSpuId());
                    }
                    boolean refunded = wholeRef
                            || (it.getSkuId() != null && refundBySku.containsKey(it.getSkuId()));
                    BigDecimal refundedAmount = wholeRef ? wholeRefund
                            : (it.getSkuId() != null ? refundBySku.get(it.getSkuId()) : null);
                    return MallOrderItemVO.builder()
                            .id(it.getId())
                            .spuId(it.getSpuId())
                            .skuId(it.getSkuId())
                            .spuName(it.getSpuName())
                            .skuSpecs(it.getSkuSpecs())
                            .price(it.getPrice())
                            .qty(it.getQty())
                            .subtotal(it.getSubtotal())
                            .extraAmount(it.getExtraAmount())
                            .serviceInfo(it.getServiceInfo())
                            .pic(pic)
                            .refunded(refunded)
                            .refundedAmount(refundedAmount)
                            .build();
                }).collect(Collectors.toList());
        // 前端数字 status：0已取消/1待付款/2待发货/3待收货/4待评价/5已完成/6退款中
        Integer statusCode = OrderServiceImpl.toStatusCode(o.getStatus());
        return MallOrderVO.builder()
                .id(o.getId())
                .orderNo(o.getOrderNo())
                .status(o.getStatus())
                .statusCode(statusCode)
                .totalAmount(o.getTotalAmount())
                .payAmount(o.getPayAmount())
                .address(o.getAddress())
                .consignee(o.getConsignee())
                .phone(o.getPhone())
                .payMethod(o.getPayMethod())
                .remark(o.getRemark())
                .pointsDeducted(o.getPointsDeducted())
                .pointsAmount(o.getPointsAmount())
                .createTime(o.getCreateTime() == null ? null : o.getCreateTime().toString())
                .items(ivos)
                .build();
    }
}
