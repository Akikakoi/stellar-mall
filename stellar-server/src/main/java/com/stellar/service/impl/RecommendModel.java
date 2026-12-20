package com.stellar.service.impl;

import com.stellar.entity.Spu;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** 推荐内存模型快照：商品索引、行为/搜索/曝光画像、相似度、热度与向量。 */
final class RecommendModel {
    final Map<Long, Spu> spuById = new HashMap<>();
    final List<Spu> activeItems = new ArrayList<>();
    final Set<Long> activeIds = new HashSet<>();
    final Map<String, Map<Long, Double>> profileItem = new HashMap<>();
    /** 搜索意图：画像键 → 商品 → 意图分（与 profileItem 分离，避免被当成已交互） */
    final Map<String, Map<Long, Double>> profileSearch = new HashMap<>();
    /** 搜索意图来源词：画像键 → 商品 → 触发匹配的关键词（用于推荐理由） */
    final Map<String, Map<Long, String>> profileSearchKeyword = new HashMap<>();
    /** 曝光疲劳：画像键 → 商品 → 加权“曝光未点击”次数 */
    final Map<String, Map<Long, Double>> profileFatigue = new HashMap<>();
    /** 商品可检索文本（名称 + 副标题 + 简介前 200 字，已归一化） */
    final Map<Long, String> searchText = new HashMap<>();
    final Map<Long, Map<Long, Double>> itemSimilar = new HashMap<>();
    /** UserCF：画像键 → 相似画像键 → 余弦相似度（仅保留 topK 近邻） */
    final Map<String, Map<String, Double>> userSimilar = new HashMap<>();
    final Map<Long, Double> popularity = new HashMap<>();
    final Map<String, Map<Long, Double>> profileCategory = new HashMap<>();
    final Map<String, Double> profileAvgPrice = new HashMap<>();
    /** 在售商品 ES nameVec 向量（double[] → float[]），ES 不可用时为空。 */
    final Map<Long, float[]> vecById = new HashMap<>();
}
