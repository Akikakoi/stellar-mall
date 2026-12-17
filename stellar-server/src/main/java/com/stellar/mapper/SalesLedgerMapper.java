package com.stellar.mapper;

import com.stellar.entity.SalesLedger;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

@Mapper
public interface SalesLedgerMapper {

    SalesLedger getByBizKey(@Param("bizKey") String bizKey);

    int insert(SalesLedger ledger);
}
