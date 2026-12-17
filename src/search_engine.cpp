#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

using Clock = std::chrono::steady_clock;
using Word = uint64_t;
using Points = std::array<Word, 6>; // up to 18*18 points
constexpr int capacity = 324;

template<int W> struct Mask {
    std::array<Word, W> words{};
    void add(int d) { words[W == 1 ? 0 : d / 64] |= Word(1) << (d % 64); }
    void merge(const Mask& m) {
        for (int i = 0; i < W; ++i) words[i] |= m.words[i];
    }
    bool intersects(const Mask& m) const {
        Word overlap = 0;
        for (int i = 0; i < W; ++i) overlap |= words[i] & m.words[i];
        return overlap != 0;
    }
    int count() const {
        int result = 0;
        for (Word w : words) result += std::popcount(w);
        return result;
    }
};

inline void mark(Points& bits, int p) { bits[p / 64] |= Word(1) << (p % 64); }

struct Grid {
    int n, count;
    std::vector<std::array<unsigned char, capacity>> distance;
    std::array<int, 192> weight{};
    std::array<int, capacity + 1> reciprocal{};
    std::vector<Points> suffix;
    std::vector<std::array<uint16_t, capacity>> line_id;
    std::vector<Points> lines{Points{}}; // zero means the pair has not been visited
    Grid(int n) : n(n), count(n*n), distance(count), suffix(count), line_id(count) {
        std::array<int, 579> ids;
        ids.fill(-1);
        int next = 0;
        for (int p = 0; p < count; ++p) {
            for (int q = p+1; q < count; ++q) {
                if (line_id[p][q]) continue;
                // For an unvisited line, lexicographic order encounters its
                // first two lattice points first, so (dx,dy) is primitive.
                int dx = q/n-p/n, dy = q%n-p%n;
                auto id = static_cast<uint16_t>(lines.size());
                lines.emplace_back(Points{});
                std::array<int, 18> members;
                int length = 0;
                for (int x = p/n, y = p%n; x < n && y >= 0 && y < n; x += dx, y += dy) {
                    int b = x*n+y;
                    mark(lines[id], b);
                    for (int j = 0; j < length; ++j) {
                        int a = members[j], steps = length-j;
                        int& d = ids[steps*steps*(dx*dx+dy*dy)];
                        if (d < 0) d = next++;
                        distance[a][b] = distance[b][a] = static_cast<unsigned char>(d);
                        line_id[a][b] = line_id[b][a] = id;
                        mark(suffix[a], b);
                        ++weight[d];
                    }
                    members[length++] = b;
                }
            }
        }
        for (int i = 0; i < next; ++i) weight[i] = 1000000 / weight[i];
        for (int i = 1; i <= count; ++i) reciprocal[i] = 100000 / i;
    }
};

template<int W, bool Bound> class Branch {
    struct Candidate { Mask<W> links; int point, priority; };
    const Grid& g;
    int target;
    long long limit;
    std::vector<std::array<Candidate, capacity>> levels;
    std::array<int, 19> selected{};
    std::array<long long, 19> depths{};
    std::array<int, 192> frequency{};
    long long nodes = 0, roots = 0, mask_prunes = 0;
    int first_index, second_index; // optional work slice, in deterministic rarity order
    bool found = false;
    Clock::time_point started = Clock::now();

    void order(Candidate* c, int count, int depth) {
        if (count < 2) return;
        frequency.fill(0);
        for (int i = 0; i < count; ++i) {
            const auto& row = g.distance[c[i].point];
            for (int j = 0; j < depth; ++j) ++frequency[row[selected[j]]];
        }
        for (int i = 0; i < count; ++i) {
            const auto& row = g.distance[c[i].point];
            int priority = 0;
            for (int j = 0; j < depth; ++j) {
                int d = row[selected[j]];
                priority += g.reciprocal[frequency[d]] + g.weight[d];
            }
            c[i].priority = priority;
        }
        std::sort(c, c+count, [](const Candidate& a, const Candidate& b) {
            return a.priority == b.priority ? a.point < b.point : a.priority > b.priority;
        });
    }

    bool enough(Candidate* c, int count, int depth, Mask<W> used) {
        Mask<W> available;
        for (int i = 0; i < count; ++i) available.merge(c[i].links);
        int links = available.count();
        int remaining = target-depth;
        if constexpr (Bound) {
            if (links < depth*remaining) return false;
        }
        int needed = (target*(target-1)-depth*(depth-1))/2;
        if (links >= needed) return true;
        // The two sets are disjoint. Counting their union also excludes used
        // distances while adding candidate-candidate edges in batches.
        available.merge(used);
        int target_pairs = target*(target-1)/2;
        for (int i = 0; i+1 < count; ++i) {
            const auto& row = g.distance[c[i].point];
            for (int j = i+1; j < count; ++j) available.add(row[c[j].point]);
            if (available.count() >= target_pairs) return true;
        }
        return false;
    }

    void visit(int depth, int count, Mask<W> used) {
        ++nodes;
        ++depths[depth];
        if ((nodes & 0x3fffff) == 0 && Clock::now() >= next_report) {
            std::fprintf(stderr, "progress nodes=%lld\n", nodes);
            next_report = Clock::now() + std::chrono::minutes(10);
        }
        int need = target-depth;
        Candidate* c = levels[depth].data();
        if (count < need || !enough(c, count, depth, used)) return;
        order(c, count, depth);
        if (need == 1) {
            selected[depth] = c[0].point;
            ++nodes;
            ++depths[depth+1];
            found = true;
            return;
        }
        int slice = depth == 1 ? first_index : depth == 2 ? second_index : -1;
        int begin = slice < 0 ? 0 : slice;
        int end = slice < 0 ? count-need : std::min(slice, count-need);
        for (int i = begin; i <= end; ++i) {
            if (nodes >= limit) return;
            int p = c[i].point;
            selected[depth] = p;
            auto next_used = used;
            next_used.merge(c[i].links);
            auto* children = levels[depth+1].data();
            const auto& row = g.distance[p];
            int length = 0;
            // Each candidate keeps its distances to the prefix. Extending it
            // requires only disjointness and one new distance bit.
            auto compatible = [&](int j, Mask<W>& extended) {
                int d = row[c[j].point];
                if (c[i].links.intersects(c[j].links)) return false;
                int word = W == 1 ? 0 : d/64;
                Word bit = Word(1) << (d%64);
                if ((next_used.words[word] | c[j].links.words[word]) & bit) return false;
                extended = c[j].links;
                extended.words[word] |= bit;
                return true;
            };
            if constexpr (!Bound) {
                for (int j = i+1; j < count; ++j) {
                    Mask<W> links;
                    if (compatible(j, links)) children[length++] = {links, c[j].point, 0};
                }
            } else {
                // In small suffixes delay all writes to the next level until
                // popcount proves enough compatible points survive.
                if (count-i-1 <= 64) {
                    Word live = 0;
                    for (int j = i+1; j < count; ++j) {
                        Mask<W> links;
                        if (compatible(j, links)) live |= Word(1) << (j-i-1);
                    }
                    if (std::popcount(live) < need-1) { ++mask_prunes; continue; }
                    while (live) {
                        int j = i+1+std::countr_zero(live);
                        auto links = c[j].links;
                        links.add(row[c[j].point]);
                        children[length++] = {links, c[j].point, 0};
                        live &= live-1;
                    }
                } else {
                    // For large suffixes count compatible points in a point
                    // bitset before copying their masks to the next level.
                    Points live{}; // bits index suffix positions in rarity order
                    for (int j = i+1; j < count; ++j) {
                        Mask<W> links;
                        if (!compatible(j, links)) continue;
                        mark(live, j-i-1);
                    }
                    int cardinality = 0;
                    for (auto w : live) cardinality += std::popcount(w);
                    if (cardinality < need-1) { ++mask_prunes; continue; }
                    for (int w = 0; w < (count-i-1+63)/64; ++w) {
                        for (Word bits = live[w]; bits; bits &= bits-1) {
                            int j = i+1+64*w+std::countr_zero(bits);
                            auto links = c[j].links;
                            links.add(row[c[j].point]);
                            children[length++] = {links, c[j].point, 0};
                        }
                    }
                }
            }
            visit(depth+1, length, next_used);
            if (found) return;
        }
    }

    Clock::time_point next_report = started + std::chrono::minutes(10);
public:
    Branch(const Grid& grid, int k, long long cap, int first, int second)
        : g(grid), target(k), limit(cap), levels(k+1), first_index(first), second_index(second) {}
    void run(int root_filter) {
        for (int r = 0; r <= (g.n-1)/2; ++r) {
            if (root_filter >= 0 && r != root_filter) continue;
            selected[0] = r;
            int count = 0;
            for (int w = 0; w < (g.count+63)/64; ++w) {
                Word bits = g.suffix[r][w];
                while (bits) {
                    int p = 64*w+std::countr_zero(bits);
                    Mask<W> m;
                    m.add(g.distance[r][p]);
                    levels[1][count++] = {m, p, 0};
                    bits &= bits-1;
                }
            }
            visit(1, count, {});
            if (found || nodes >= limit) break;
            ++roots;
        }
        double elapsed = std::chrono::duration<double>(Clock::now()-started).count();
        std::printf("{\"status\":\"%s\",\"nodes\":%lld,\"engine_seconds\":%.9f,"
                    "\"roots_done\":%lld,\"mask_prunes\":%lld,\"depth_nodes\":[",
                    found ? "found" : nodes >= limit ? "capped" : "exhausted", nodes, elapsed, roots, mask_prunes);
        for (int i = 0; i <= target; ++i) std::printf("%s%lld", i ? "," : "", depths[i]);
        std::printf("],\"point_ids\":[");
        if (found) for (int i = 0; i < target; ++i) std::printf("%s%d", i ? "," : "", selected[i]);
        std::puts("]}");
    }
};

int main(int argc, char** argv) {
    if (argc != 8) { std::fputs("usage: worker branch|mask n target cap root rank1 rank2 (-1=all)\n", stderr); return 2; }
    try {
        std::string mode = argv[1];
        int n = std::stoi(argv[2]), k = std::stoi(argv[3]);
        long long cap = std::stoll(argv[4]);
        int root = std::stoi(argv[5]), first = std::stoi(argv[6]), second = std::stoi(argv[7]);
        if ((mode != "branch" && mode != "mask") || n < 2 || n > 18 || k < 2 || k > 18 ||
            cap < 0 || root < -1 || root > (n-1)/2 || first < -1 || second < -1 ||
            (n == 18 && cap == 0)) throw std::invalid_argument("invalid grid, target, slice or pilot limit");
        if (cap == 0) cap = std::numeric_limits<long long>::max();
        Grid grid(n);
        if (n <= 10) {
            if (mode == "branch") Branch<1,false>(grid,k,cap,first,second).run(root);
            else Branch<1,true>(grid,k,cap,first,second).run(root);
        } else {
            if (mode == "branch") Branch<3,false>(grid,k,cap,first,second).run(root);
            else Branch<3,true>(grid,k,cap,first,second).run(root);
        }
    } catch (const std::exception& e) { std::fprintf(stderr, "%s\n", e.what()); return 2; }
}
