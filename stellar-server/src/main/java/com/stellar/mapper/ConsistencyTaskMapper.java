package com.stellar.mapper;

import com.stellar.entity.ConsistencyTask;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.time.LocalDateTime;
import java.util.List;

@Mapper
public interface ConsistencyTaskMapper {

    int insert(ConsistencyTask task);

    ConsistencyTask getById(@Param("id") Long id);

    ConsistencyTask getByBizKey(@Param("bizKey") String bizKey);

    /** 拉取到期且待处理的任务。 */
    List<ConsistencyTask> listDue(@Param("now") LocalDateTime now, @Param("limit") int limit);

    /** 原子占位：PENDING → PROCESSING。返回 1 表示抢占成功。 */
    int claim(@Param("id") Long id, @Param("now") LocalDateTime now);

    /** 回收处理租约超时的任务（进程崩溃等场景）。 */
    int resetStaleProcessing(@Param("staleBefore") LocalDateTime staleBefore,
                             @Param("now") LocalDateTime now);

    int markSuccess(@Param("id") Long id,
                    @Param("retryCount") int retryCount,
                    @Param("now") LocalDateTime now);

    int markFailed(@Param("id") Long id,
                   @Param("status") int status,
                   @Param("retryCount") int retryCount,
                   @Param("nextRetryTime") LocalDateTime nextRetryTime,
                   @Param("now") LocalDateTime now,
                   @Param("lastErrorMsg") String lastErrorMsg);

    /** 管理员手动重试：重置为待处理（不抢占正在处理中的任务）。 */
    int resetForRetry(@Param("id") Long id, @Param("now") LocalDateTime now);

    long countByStatus(@Param("status") int status);

    long countAll();

    long countFiltered(@Param("status") Integer status,
                       @Param("taskType") String taskType,
                       @Param("bizId") String bizId);

    List<ConsistencyTask> pageFiltered(@Param("offset") int offset,
                                       @Param("limit") int limit,
                                       @Param("status") Integer status,
                                       @Param("taskType") String taskType,
                                       @Param("bizId") String bizId);
}
