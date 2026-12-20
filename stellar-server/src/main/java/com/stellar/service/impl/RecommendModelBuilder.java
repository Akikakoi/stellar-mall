package com.stellar.service.impl;

import com.stellar.elasticsearch.doc.SpuDocument;
import com.stellar.entity.Spu;
import com.stellar.entity.UserBehavior;
import com.stellar.mapper.SpuMapper;
import com.stellar.mapper.UserBehaviorMapper;
import com.stellar.properties.RecommendProperties;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.elasticsearch.client.elc.NativeQuery;
import org.springframework.data.elasticsearch.core.ElasticsearchOperations;
import org.springframework.data.elasticsearch.core.SearchHit;
import org.springframework.data.elasticsearch.core.SearchHits;

import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** 推荐模型构建：商品索引、行为画像、搜索意图、曝光疲劳、相似度、热度与 ES 向量。 */
@Slf4j
final class RecommendModelBuilder {

    private static final double ITEM_SCORE_CAP = 15.0;
    /** 曝光疲劳的半衰天数：比行为衰减快，用户口味变化更快 */
    private static final double EXPOSURE_HALF_LIFE_DAYS = 14.0;

    private final SpuMapper spuMapper;
    private final UserBehaviorMapper behaviorMapper;
    private final RecommendProperties props;
    private final ObjectProvider<ElasticsearchOperations> esOpsProvider;

    RecommendModelBuilder(SpuMapper spuMapper, UserBehaviorMapper behaviorMapper,
                          RecommendProperties props, ObjectProvider<ElasticsearchOperations> esOpsProvider) {
        this.spuMapper = spuMapper;
        this.behaviorMapper = behaviorMapper;
        this.props = props;
        this.esOpsProvider = esOpsProvider;
    }

    RecommendModel build() {
        RecommendModel m = new RecommendModel();
        for (Spu s : spuMapper.listAll()) {
            if (s == null || s.getId() == null) continue;
            m.spuById.put(s.getId(), s);
            m.searchText.put(s.getId(), RecommendSupport.buildSearchText(s));
            if (Integer.valueOf(1).equals(s.getStatus())
                    && s.getMainImage() != null && !s.getMainImage().isEmpty()) {
                m.activeItems.add(s);
                m.activeIds.add(s.getId());
            }
        }

        List<UserBehavior> behaviors = behaviorMapper.listRecentForRecommendation(props.getBehaviorDays());
        int used = 0;
        int searchHits = 0;
        for (UserBehavior b : behaviors) {
            if (b.getEventTime() == null) continue;
            String key = RecommendSupport.profileKey(b.getUserId(), b.getDeviceId());
            if (key == null) continue;
            if ("search".equals(b.getEventType())) {
                searchHits += applySearchIntent(m, key, b);
                continue;
            }
            if (b.getSpuId() == null) continue;
            Spu s = m.spuById.get(b.getSpuId());
            if (s == null) continue;
            double w = RecommendSupport.eventWeight(b.getEventType());
            if (w <= 0) continue;
            long days = Math.max(0, ChronoUnit.DAYS.between(b.getEventTime().toLocalDate(), LocalDate.now()));
            double decay = Math.exp(-days / 30.0);
            m.profileItem.computeIfAbsent(key, k -> new HashMap<>())
                    .merge(b.getSpuId(), w * decay, Double::sum);
            used++;
        }
        for (Map<Long, Double> scores : m.profileItem.values()) {
            scores.replaceAll((k, v) -> Math.min(v, ITEM_SCORE_CAP));
        }

        int exposureHits = buildExposureFatigue(m, behaviors);
        buildSimilarities(m);
        buildUserSimilarities(m);
        buildPopularity(m);
        buildProfiles(m);
        loadItemVectors(m);

        log.info("[recommend] model built: profiles={}, searchProfiles={}, fatigueProfiles={}, "
                        + "activeItems={}, behaviors={}, searchHits={}, exposureHits={}, similarItems={}, "
                        + "userSimProfiles={}, vectors={}",
                m.profileItem.size(), m.profileSearch.size(), m.profileFatigue.size(), m.activeItems.size(),
                used, searchHits, exposureHits, m.itemSimilar.size(), m.userSimilar.size(), m.vecById.size());
        return m;
    }

    /**
     * 曝光未点击负反馈：view_item_list 里出现过、但该画像从未与之交互的商品累计疲劳分。
     * 已交互的商品本来就会被排除，所以用 profileItem 是否含该商品作为“看过且没点”的判据；
     * 推荐位曝光（recommend_*）权重 1.0，首页/类目/搜索列表曝光 0.5——列表位没点开更可能只是没往下滑。
     */
    private int buildExposureFatigue(RecommendModel m, List<UserBehavior> behaviors) {
        if (!props.isExposureNegativeEnabled()) return 0;
        int hits = 0;
        for (UserBehavior b : behaviors) {
            if (!"view_item_list".equals(b.getEventType()) || b.getEventTime() == null) continue;
            String key = RecommendSupport.profileKey(b.getUserId(), b.getDeviceId());
            if (key == null) continue;
            double sceneWeight = RecommendSupport.exposureSceneWeight(b.getScene());
            if (sceneWeight <= 0) continue;
            List<Long> ids = RecommendSupport.parseExposureSpuIds(b.getExtra());
            if (ids.isEmpty()) continue;

            Map<Long, Double> acted = m.profileItem.getOrDefault(key, Map.of());
            long days = Math.max(0, ChronoUnit.DAYS.between(b.getEventTime().toLocalDate(), LocalDate.now()));
            double decay = Math.exp(-days / EXPOSURE_HALF_LIFE_DAYS);
            Map<Long, Double> fatigue = m.profileFatigue.computeIfAbsent(key, k -> new HashMap<>());
            for (Long id : ids) {
                if (!m.activeIds.contains(id) || acted.containsKey(id)) continue;
                fatigue.merge(id, sceneWeight * decay, Double::sum);
                hits++;
            }
        }
        return hits;
    }

    /**
     * 把一条 search 行为落成“关键词 → 商品”的意图分（只进 profileSearch，不进 profileItem）。
     * 匹配只针对商品名称与副标题：描述文本里“游戏/电脑/手机”这类泛词太多，会把搜索意图扩散到无关类目。
     * 拼写纠错不在这里做——前端「您是不是要找」确认后会用正确词重新上报 search，正确词本身就在库里。
     * 返回命中商品数，用于构建日志观测搜索信号的实际覆盖。
     */
    private int applySearchIntent(RecommendModel m, String key, UserBehavior b) {
        String kw = RecommendSupport.normalizeText(b.getKeyword());
        if (kw.length() < 2 || kw.length() > 40) return 0;
        String display = b.getKeyword().trim();
        if (display.length() > 20) display = display.substring(0, 20);

        Map<Long, Double> matched = new LinkedHashMap<>();
        for (Map.Entry<Long, String> e : m.searchText.entrySet()) {
            double s = RecommendSupport.keywordScore(kw, e.getValue());
            if (s >= props.getSearchIntentMinScore()) matched.put(e.getKey(), s);
        }
        if (matched.isEmpty()) return 0;

        long days = Math.max(0, ChronoUnit.DAYS.between(b.getEventTime().toLocalDate(), LocalDate.now()));
        double base = props.getSearchEventWeight() * Math.exp(-days / 30.0);
        Map<Long, Double> scores = m.profileSearch.computeIfAbsent(key, k -> new HashMap<>());
        Map<Long, String> keywords = m.profileSearchKeyword.computeIfAbsent(key, k -> new HashMap<>());
        for (Map.Entry<Long, Double> e : matched.entrySet()) {
            scores.merge(e.getKey(), e.getValue() * base, Double::sum);
            keywords.putIfAbsent(e.getKey(), display);
        }
        return matched.size();
    }

    /** 从 ES 拉取在售商品 nameVec 到内存模型（模型每 TTL 重建时刷新）。 */
    private void loadItemVectors(RecommendModel m) {
        if (!props.isVectorEnabled()) return;
        ElasticsearchOperations esOps = esOpsProvider.getIfAvailable();
        if (esOps == null || m.activeIds.isEmpty()) return;
        try {
            NativeQuery query = NativeQuery.builder()
                    .withQuery(q -> q.term(t -> t.field("status").value(1L)))
                    .withPageable(PageRequest.of(0, Math.max(1, m.activeIds.size())))
                    .build();
            SearchHits<SpuDocument> hits = esOps.search(query, SpuDocument.class);
            for (SearchHit<SpuDocument> hit : hits) {
                SpuDocument doc = hit.getContent();
                if (doc == null || doc.getId() == null || !m.activeIds.contains(doc.getId())) continue;
                double[] vec = doc.getNameVec();
                if (vec == null || vec.length == 0) continue;
                float[] fv = new float[vec.length];
                for (int i = 0; i < vec.length; i++) fv[i] = (float) vec[i];
                m.vecById.put(doc.getId(), fv);
            }
            log.info("[recommend] item vectors loaded: {}/{}", m.vecById.size(), m.activeIds.size());
        } catch (Exception ex) {
            log.warn("[recommend] load item vectors failed, vector recall skipped this round: {}", ex.getMessage());
        }
    }

    private void buildSimilarities(RecommendModel m) {
        Map<Long, Map<Long, Double>> dot = new HashMap<>();
        Map<Long, Double> norm = new HashMap<>();

        for (Map<Long, Double> scores : m.profileItem.values()) {
            List<Map.Entry<Long, Double>> items = new ArrayList<>(scores.entrySet());
            items.sort(Map.Entry.<Long, Double>comparingByValue().reversed());
            if (items.size() > props.getMaxItemsPerUser()) {
                items = items.subList(0, props.getMaxItemsPerUser());
            }
            for (Map.Entry<Long, Double> e : items) {
                norm.merge(e.getKey(), e.getValue() * e.getValue(), Double::sum);
            }
            for (int i = 0; i < items.size(); i++) {
                for (int j = i + 1; j < items.size(); j++) {
                    long a = items.get(i).getKey();
                    long b = items.get(j).getKey();
                    double v = items.get(i).getValue() * items.get(j).getValue();
                    dot.computeIfAbsent(a, k -> new HashMap<>()).merge(b, v, Double::sum);
                    dot.computeIfAbsent(b, k -> new HashMap<>()).merge(a, v, Double::sum);
                }
            }
        }

        for (Map.Entry<Long, Map<Long, Double>> e : dot.entrySet()) {
            long a = e.getKey();
            double na = norm.getOrDefault(a, 0.0);
            if (na <= 0) continue;
            List<Map.Entry<Long, Double>> sims = new ArrayList<>();
            for (Map.Entry<Long, Double> se : e.getValue().entrySet()) {
                long b = se.getKey();
                double nb = norm.getOrDefault(b, 0.0);
                if (nb <= 0) continue;
                double sim = se.getValue() / Math.sqrt(na * nb);
                if (sim > 0.01) sims.add(Map.entry(b, sim));
            }
            sims.sort(Map.Entry.<Long, Double>comparingByValue().reversed());
            if (sims.size() > props.getMaxSimilarPerItem()) {
                sims = sims.subList(0, props.getMaxSimilarPerItem());
            }
            Map<Long, Double> similar = new LinkedHashMap<>();
            for (Map.Entry<Long, Double> se : sims) similar.put(se.getKey(), se.getValue());
            if (!similar.isEmpty()) m.itemSimilar.put(a, similar);
        }
    }

    /**
     * UserCF 相似度：画像间余弦相似度，与 ItemCF 共用同一份商品行为打分（单画像 topN 截断）。
     * 商品数不足的画像（多为单次浏览的游客设备）不参与，避免噪声邻居；
     * 每个画像只保留 topK 近邻，画像总数超出上限时按总得分取前列，控制 O(U²) 开销。
     */
    private void buildUserSimilarities(RecommendModel m) {
        if (props.getUserCfWeight() <= 0) return;
        List<String> keys = new ArrayList<>();
        for (Map.Entry<String, Map<Long, Double>> e : m.profileItem.entrySet()) {
            if (e.getValue().size() >= props.getUserCfMinItems()) keys.add(e.getKey());
        }
        if (keys.size() < 2) return;
        keys.sort(Comparator.comparingDouble((String k) -> profileTotal(m.profileItem.get(k))).reversed()
                .thenComparing(Comparator.naturalOrder()));
        if (keys.size() > props.getUserCfMaxProfiles()) {
            keys = new ArrayList<>(keys.subList(0, props.getUserCfMaxProfiles()));
            log.warn("[recommend] user-cf profiles capped to {}", keys.size());
        }

        Map<String, Double> norms = new HashMap<>();
        Map<Long, List<Map.Entry<String, Double>>> byItem = new HashMap<>();
        for (String key : keys) {
            List<Map.Entry<Long, Double>> items = new ArrayList<>(m.profileItem.get(key).entrySet());
            items.sort(Map.Entry.<Long, Double>comparingByValue().reversed());
            if (items.size() > props.getMaxItemsPerUser()) {
                items = items.subList(0, props.getMaxItemsPerUser());
            }
            double norm = 0.0;
            for (Map.Entry<Long, Double> e : items) norm += e.getValue() * e.getValue();
            if (norm <= 0) continue;
            norms.put(key, norm);
            for (Map.Entry<Long, Double> e : items) {
                byItem.computeIfAbsent(e.getKey(), k -> new ArrayList<>())
                        .add(Map.entry(key, e.getValue()));
            }
        }

        Map<String, Map<String, Double>> dot = new HashMap<>();
        for (List<Map.Entry<String, Double>> entries : byItem.values()) {
            for (int i = 0; i < entries.size(); i++) {
                for (int j = i + 1; j < entries.size(); j++) {
                    String a = entries.get(i).getKey();
                    String b = entries.get(j).getKey();
                    double v = entries.get(i).getValue() * entries.get(j).getValue();
                    dot.computeIfAbsent(a, k -> new HashMap<>()).merge(b, v, Double::sum);
                    dot.computeIfAbsent(b, k -> new HashMap<>()).merge(a, v, Double::sum);
                }
            }
        }
        for (Map.Entry<String, Map<String, Double>> e : dot.entrySet()) {
            double na = norms.getOrDefault(e.getKey(), 0.0);
            if (na <= 0) continue;
            List<Map.Entry<String, Double>> sims = new ArrayList<>();
            for (Map.Entry<String, Double> se : e.getValue().entrySet()) {
                double nb = norms.getOrDefault(se.getKey(), 0.0);
                if (nb <= 0) continue;
                double sim = se.getValue() / Math.sqrt(na * nb);
                if (sim >= props.getUserCfMinSimilarity()) sims.add(Map.entry(se.getKey(), sim));
            }
            sims.sort(Map.Entry.<String, Double>comparingByValue().reversed());
            if (sims.size() > props.getSimilarUserTopK()) {
                sims = sims.subList(0, props.getSimilarUserTopK());
            }
            if (sims.isEmpty()) continue;
            Map<String, Double> similar = new LinkedHashMap<>();
            for (Map.Entry<String, Double> se : sims) similar.put(se.getKey(), se.getValue());
            m.userSimilar.put(e.getKey(), similar);
        }
    }

    private static double profileTotal(Map<Long, Double> scores) {
        double total = 0.0;
        if (scores != null) {
            for (double v : scores.values()) total += v;
        }
        return total;
    }

    private void buildPopularity(RecommendModel m) {
        for (Map<Long, Double> scores : m.profileItem.values()) {
            for (Map.Entry<Long, Double> e : scores.entrySet()) {
                m.popularity.merge(e.getKey(), e.getValue(), Double::sum);
            }
        }
        for (Spu s : m.activeItems) {
            double base = 0.0;
            if (s.getSaleCount() != null && s.getSaleCount() > 0) {
                base += Math.log1p(s.getSaleCount()) * 0.5;
            }
            if (s.getCommentCount() != null && s.getCommentCount() > 0) {
                base += Math.log1p(s.getCommentCount()) * 0.2;
            }
            if (Integer.valueOf(1).equals(s.getIsHot())) base += 0.8;
            if (Integer.valueOf(1).equals(s.getIsNew())) base += 0.4;
            if (base > 0) m.popularity.merge(s.getId(), base, Double::sum);
        }
    }

    private void buildProfiles(RecommendModel m) {
        Set<String> keys = new HashSet<>(m.profileItem.keySet());
        keys.addAll(m.profileSearch.keySet());
        for (String key : keys) {
            Map<Long, Double> cat = new HashMap<>();
            double total = 0.0;
            double weightedPrice = 0.0;
            for (Map.Entry<Long, Double> ie : m.profileItem.getOrDefault(key, Map.of()).entrySet()) {
                Spu s = m.spuById.get(ie.getKey());
                if (s == null) continue;
                double score = ie.getValue();
                total += score;
                if (s.getCategoryId() != null) {
                    cat.merge(s.getCategoryId(), score, Double::sum);
                }
                if (s.getMinPrice() != null) {
                    weightedPrice += s.getMinPrice().doubleValue() * score;
                }
            }
            // 搜索意图折半计入类目/价格画像：一条搜索词不应压过多次真实浏览行为
            for (Map.Entry<Long, Double> ie : m.profileSearch.getOrDefault(key, Map.of()).entrySet()) {
                Spu s = m.spuById.get(ie.getKey());
                if (s == null) continue;
                double score = ie.getValue() * 0.5;
                total += score;
                if (s.getCategoryId() != null) {
                    cat.merge(s.getCategoryId(), score, Double::sum);
                }
                if (s.getMinPrice() != null) {
                    weightedPrice += s.getMinPrice().doubleValue() * score;
                }
            }
            if (total > 0) {
                final double catTotal = total;
                cat.replaceAll((k, v) -> v / catTotal);
                m.profileAvgPrice.put(key, weightedPrice / total);
            }
            m.profileCategory.put(key, cat);
        }
    }
}
