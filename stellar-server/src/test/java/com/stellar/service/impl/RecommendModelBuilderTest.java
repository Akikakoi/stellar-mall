package com.stellar.service.impl;

import com.stellar.entity.Spu;
import com.stellar.entity.UserBehavior;
import com.stellar.mapper.SpuMapper;
import com.stellar.mapper.UserBehaviorMapper;
import com.stellar.properties.RecommendProperties;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.data.elasticsearch.core.ElasticsearchOperations;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.Mockito.when;

/**
 * 推荐模型构建单测：UserCF 用户-用户余弦相似度的门槛、余弦值与截断逻辑。
 * ES provider 取不到 bean，向量加载自动跳过。
 */
@ExtendWith(MockitoExtension.class)
@DisplayName("推荐模型构建：UserCF 用户相似度")
class RecommendModelBuilderTest {

    @Mock private UserBehaviorMapper behaviorMapper;
    @Mock private SpuMapper spuMapper;
    @Mock private ObjectProvider<ElasticsearchOperations> esOpsProvider;

    @BeforeEach
    void setUp() {
        when(spuMapper.listAll()).thenReturn(List.of(spu(1), spu(2), spu(3), spu(4), spu(5)));
    }

    private static Spu spu(long id) {
        return Spu.builder().id(id).name("商品" + id).categoryId(1L).categoryName("分类1")
                .minPrice(BigDecimal.valueOf(100)).maxPrice(BigDecimal.valueOf(100))
                .mainImage("img").status(1).saleCount(1).commentCount(0).build();
    }

    private static UserBehavior bh(Long userId, String deviceId, long spuId) {
        return UserBehavior.builder()
                .userId(userId).deviceId(deviceId == null ? "" : deviceId)
                .spuId(spuId).eventType("view_item").eventTime(LocalDateTime.now())
                .build();
    }

    private RecommendModel build(RecommendProperties props) {
        return new RecommendModelBuilder(spuMapper, behaviorMapper, props, esOpsProvider).build();
    }

    private void stubThreeProfiles() {
        // u:1={1,2,3} u:2={1,2,4} u:3={3,4,5}：任意两两余弦最高 2/3，不会出现 1.0
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1), bh(1L, null, 2), bh(1L, null, 3),
                bh(2L, null, 1), bh(2L, null, 2), bh(2L, null, 4),
                bh(3L, null, 3), bh(3L, null, 4), bh(3L, null, 5)
        ));
    }

    @Test
    @DisplayName("画像余弦相似度：重合商品决定相似度，商品数不足门槛的画像不参与")
    void buildsCosineSimilarityBetweenProfiles() {
        when(behaviorMapper.listRecentForRecommendation(anyInt())).thenReturn(List.of(
                bh(1L, null, 1), bh(1L, null, 2), bh(1L, null, 3),
                bh(2L, null, 1), bh(2L, null, 2), bh(2L, null, 4),
                bh(3L, null, 1), bh(3L, null, 2),
                bh(null, "dev-1", 1), bh(null, "dev-1", 2), bh(null, "dev-1", 4)
        ));

        RecommendModel m = build(new RecommendProperties());

        // u:1 = {1,2,3} 与 u:2 / d:dev-1 = {1,2,4}：重合 2 项，余弦 = 2/3
        assertEquals(2.0 / 3.0, m.userSimilar.get("u:1").get("u:2"), 1e-6);
        assertEquals(2.0 / 3.0, m.userSimilar.get("u:1").get("d:dev-1"), 1e-6);
        assertEquals(2, m.userSimilar.get("u:1").size(), "只有 2 个商品的 u:3 不应成为邻居");
        assertFalse(m.userSimilar.containsKey("u:3"));
    }

    @Test
    @DisplayName("userCfWeight=0 时不构建用户相似度")
    void disabledWhenWeightZero() {
        stubThreeProfiles();
        RecommendProperties props = new RecommendProperties();
        props.setUserCfWeight(0.0);

        RecommendModel m = build(props);

        assertTrue(m.userSimilar.isEmpty());
    }

    @Test
    @DisplayName("topK 上限与相似度阈值生效")
    void respectsTopKAndMinSimilarity() {
        stubThreeProfiles();
        RecommendProperties topK = new RecommendProperties();
        topK.setSimilarUserTopK(1);
        assertEquals(1, build(topK).userSimilar.get("u:1").size(), "topK=1 只保留一个近邻");

        RecommendProperties strict = new RecommendProperties();
        strict.setUserCfMinSimilarity(0.99);
        assertTrue(build(strict).userSimilar.isEmpty(), "阈值高于任何余弦相似度时没有邻居");
    }

    @Test
    @DisplayName("画像数超过上限时截断")
    void capsProfileCount() {
        stubThreeProfiles();
        RecommendProperties props = new RecommendProperties();
        props.setUserCfMaxProfiles(2);

        RecommendModel m = build(props);

        assertEquals(2, m.userSimilar.size());
    }
}
