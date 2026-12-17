package com.stellar.service.impl;

import com.stellar.entity.SalesLedger;
import com.stellar.mapper.SalesLedgerMapper;
import com.stellar.mapper.SpuMapper;
import com.stellar.service.SalesCountService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

@Slf4j
@Service
@RequiredArgsConstructor
public class SalesCountServiceImpl implements SalesCountService {

    private final SalesLedgerMapper salesLedgerMapper;
    private final SpuMapper spuMapper;

    @Override
    @Transactional(propagation = Propagation.REQUIRES_NEW, rollbackFor = Exception.class)
    public boolean applyIncrement(Long orderId, Long itemId, Long spuId, int qty) {
        if (orderId == null || itemId == null || spuId == null || qty <= 0) {
            return false;
        }
        String bizKey = SalesLedger.OP_INCR + ":" + orderId + ":" + itemId + ":" + spuId;
        if (!claimLedger(bizKey, SalesLedger.OP_INCR, orderId, spuId, qty)) {
            log.info("[SalesCount] 销量累加已应用过，跳过重复执行: bizKey={}", bizKey);
            return false;
        }
        int rows = spuMapper.incrSaleCount(spuId, qty);
        if (rows == 0) {
            throw new IllegalStateException("SPU 不存在，销量累加失败: spuId=" + spuId);
        }
        return true;
    }

    @Override
    @Transactional(propagation = Propagation.REQUIRES_NEW, rollbackFor = Exception.class)
    public boolean applyDecrement(Long orderId, Long itemId, Long skuId, Long spuId, int qty) {
        if (orderId == null || itemId == null || skuId == null || spuId == null || qty <= 0) {
            return false;
        }
        String bizKey = SalesLedger.OP_DECR + ":" + orderId + ":" + itemId + ":" + skuId + ":" + spuId;
        if (!claimLedger(bizKey, SalesLedger.OP_DECR, orderId, spuId, qty)) {
            log.info("[SalesCount] 销量回减已应用过，跳过重复执行: bizKey={}", bizKey);
            return false;
        }
        int rows = spuMapper.decrSaleCount(spuId, qty);
        if (rows == 0) {
            throw new IllegalStateException("SPU 不存在，销量回减失败: spuId=" + spuId);
        }
        return true;
    }

    private boolean claimLedger(String bizKey, String opType, Long orderId, Long spuId, int qty) {
        if (salesLedgerMapper.getByBizKey(bizKey) != null) {
            return false;
        }
        SalesLedger ledger = SalesLedger.builder()
                .bizKey(bizKey)
                .opType(opType)
                .orderId(orderId)
                .spuId(spuId)
                .qty(qty)
                .createTime(LocalDateTime.now())
                .build();
        try {
            salesLedgerMapper.insert(ledger);
            return true;
        } catch (DataIntegrityViolationException e) {
            // 并发/重复执行时唯一键冲突：若台账已存在则说明动作已被其它执行者应用
            if (salesLedgerMapper.getByBizKey(bizKey) != null) {
                return false;
            }
            throw e;
        }
    }
}
