package com.stellar.service.impl;

import com.stellar.entity.Cart;
import com.stellar.entity.Sku;
import com.stellar.entity.Spu;

import java.math.BigDecimal;

/** 内部行对象：一次 for 循环的计算结果传给后续步骤，避免重复查询。 */
final class OrderLine {
    final Cart cart;
    final Sku sku;
    final Spu spu;
    final int qty;
    final BigDecimal price;
    final BigDecimal subtotal;
    final BigDecimal extraAmount;
    final String serviceInfo;

    OrderLine(Cart cart, Sku sku, Spu spu, int qty, BigDecimal price, BigDecimal subtotal, BigDecimal extraAmount) {
        this(cart, sku, spu, qty, price, subtotal, extraAmount, null);
    }

    OrderLine(Cart cart, Sku sku, Spu spu, int qty, BigDecimal price, BigDecimal subtotal,
              BigDecimal extraAmount, String serviceInfo) {
        this.cart = cart;
        this.sku = sku;
        this.spu = spu;
        this.qty = qty;
        this.price = price;
        this.subtotal = subtotal;
        this.extraAmount = extraAmount == null ? BigDecimal.ZERO : extraAmount;
        this.serviceInfo = serviceInfo;
    }
}
