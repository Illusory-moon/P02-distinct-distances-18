using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;

// The Python entry point builds and drives this worker. Output is tab separated.
sealed class Grid
{
    public readonly int Size, Count, DistanceCount;
    public readonly int[][] Distance;
    public readonly int[] DistanceResidue;
    public readonly int[] Weight;

    public Grid(int size)
    {
        Size = size;
        Count = size * size;
        int[] ids = new int[2 * (size - 1) * (size - 1) + 1];
        Distance = new int[Count][];
        int nextId = 1;
        for (int a = 0; a < Count; ++a)
        {
            Distance[a] = new int[Count];
            for (int b = 0; b < Count; ++b)
            {
                int dx = a / size - b / size, dy = a % size - b % size;
                int d = dx * dx + dy * dy;
                if (d > 0 && ids[d] == 0) ids[d] = nextId++;
                Distance[a][b] = ids[d];
            }
        }
        DistanceCount = nextId - 1;
        DistanceResidue = new int[DistanceCount + 1];
        for (int a = 0; a < Count; ++a)
            for (int b = 0; b < Count; ++b)
            {
                int d = (a / size - b / size) * (a / size - b / size)
                      + (a % size - b % size) * (a % size - b % size);
                int id = Distance[a][b];
                if (id != 0) DistanceResidue[id] = d & 3;
            }
        int[] frequency = new int[nextId];
        for (int a = 0; a < Count; ++a)
            for (int b = a + 1; b < Count; ++b)
                ++frequency[Distance[a][b]];
        Weight = frequency.Select(f => f > 0 ? 1000000 / f : 0).ToArray();
    }
}

struct Mask
{
    public ulong A, B, C;

    public bool Has(int d)
    {
        ulong bit = 1UL << (d & 63);
        return (((d < 64) ? A : (d < 128) ? B : C) & bit) != 0;
    }

    public void Add(int d)
    {
        ulong bit = 1UL << (d & 63);
        if (d < 64) A |= bit;
        else if (d < 128) B |= bit;
        else C |= bit;
    }

    public bool Intersects(Mask other)
    {
        return ((A & other.A) | (B & other.B) | (C & other.C)) != 0;
    }

    public void Merge(Mask other)
    {
        A |= other.A;
        B |= other.B;
        C |= other.C;
    }

    public int Count()
    {
        return PopCount(A) + PopCount(B) + PopCount(C);
    }

    private static int PopCount(ulong x)
    {
        x -= (x >> 1) & 0x5555555555555555UL;
        x = (x & 0x3333333333333333UL) + ((x >> 2) & 0x3333333333333333UL);
        x = (x + (x >> 4)) & 0x0f0f0f0f0f0f0f0fUL;
        return (int)((x * 0x0101010101010101UL) >> 56);
    }
}

struct Candidate
{
    public int Point, Priority;
    public Mask Links;
}

abstract class Worker
{
    protected readonly Grid Grid;
    protected readonly int Target;
    protected readonly int[] Selected;
    protected readonly Stopwatch Clock = Stopwatch.StartNew();
    private readonly double seconds, interval;
    private readonly string stopFile;
    private readonly long limit;
    private double nextReport;
    public long Work;
    public int Best;
    public bool Found, Stopped;

    protected Worker(Grid grid, int target, double seconds, string stopFile,
                     long limit, double interval)
    {
        Grid = grid;
        Target = target;
        Selected = new int[target];
        this.seconds = seconds;
        this.stopFile = stopFile;
        this.limit = limit;
        this.interval = interval;
        nextReport = interval;
    }

    protected bool Checkpoint()
    {
        if (limit > 0 && Work >= limit) Stopped = true;
        if ((Work & 2047) == 0)
        {
            double elapsed = Clock.Elapsed.TotalSeconds;
            if (elapsed >= nextReport)
            {
                Emit("progress");
                nextReport = elapsed + interval;
            }
            Stopped |= seconds > 0 && elapsed >= seconds;
            Stopped |= stopFile != "-" && File.Exists(stopFile);
        }
        return Stopped;
    }

    protected void Record(int count)
    {
        if (count <= Best) return;
        Best = count;
        Found = count == Target;
        Console.WriteLine("{0}\t{1:F6}\t{2}\t{3}\t{4}",
            Found ? "found" : "best", Clock.Elapsed.TotalSeconds, Work, Best,
            string.Join(",", Selected.Take(count)));
    }

    protected virtual string Details() { return ""; }

    public void Emit(string kind)
    {
        Console.WriteLine("{0}\t{1:F6}\t{2}\t{3}\t{4}",
            kind, Clock.Elapsed.TotalSeconds, Work, Best, Details());
    }

    public abstract void Run();
}

sealed class Branch : Worker
{
    private readonly Candidate[][] levels;
    private readonly int[] frequency, touched;
    private readonly long[] depths;
    private readonly int firstRoot, stride;
    private readonly int targetPairs;
    // 0 is the historical branch search. 1 adds a residue-capacity test.
    // 2 adds a compatibility-graph coloring bound. 3 enables both tests.
    private readonly int pruningMode;
    private long sizePrunes, distancePrunes, rootsDone;

    public Branch(Grid grid, int target, double seconds, string stopFile,
                  long limit, double interval, int firstRoot, int stride,
                  int pruningMode = 0)
        : base(grid, target, seconds, stopFile, limit, interval)
    {
        levels = Enumerable.Range(0, target)
            .Select(_ => new Candidate[grid.Count]).ToArray();
        frequency = new int[grid.DistanceCount + 1];
        touched = new int[frequency.Length];
        depths = new long[target + 1];
        targetPairs = target * (target - 1) / 2;
        this.firstRoot = firstRoot;
        this.stride = stride;
        this.pruningMode = pruningMode;
    }

    public override void Run()
    {
        // Translate until x=0 is occupied and select its lowest-y point.
        // Reflect y if needed so that an anchor in the lower half suffices.
        for (int root = firstRoot; root <= (Grid.Size - 1) / 2; root += stride)
        {
            Visit(1, SetupAnchor(root), new Mask());
            if (Found || Stopped) break;
            ++rootsDone;
        }
    }

    private int SetupAnchor(int root)
    {
        Selected[0] = root;
        int count = 0;
        for (int p = root + 1; p < Grid.Count; ++p)
        {
            Candidate candidate = new Candidate { Point = p };
            candidate.Links.Add(Grid.Distance[root][p]);
            levels[1][count++] = candidate;
        }
        return count;
    }

    protected override string Details()
    {
        return string.Join(",", depths) + ";" + sizePrunes + ";" + distancePrunes
            + ";" + rootsDone + ";" + (Stopped ? "stopped" : Found ? "found" : "exhausted");
    }

    private bool EnoughDistances(Candidate[] candidates, int count, Mask used, int needed)
    {
        Mask available = new Mask();
        for (int i = 0; i < count; ++i) available.Merge(candidates[i].Links);
        int distinct = available.Count();
        if (distinct >= needed) return true;
        for (int i = 0; i < count; ++i)
        {
            int[] row = Grid.Distance[candidates[i].Point];
            for (int j = i + 1; j < count; ++j)
            {
                int d = row[candidates[j].Point];
                if (used.Has(d) || available.Has(d)) continue;
                available.Add(d);
                if (++distinct >= needed) return true;
            }
        }
        return false;
    }

    // A necessary condition using squared-distance residues modulo 4. The
    // parity classes of point coordinates determine the residue of every
    // future pair. We enumerate all possible class counts, ignoring every
    // other restriction, so rejecting here cannot remove a valid extension.
    private bool ResidueCapacity(Candidate[] candidates, int count, Mask used, int needed, int depth)
    {
        int[] selectedClasses = new int[4];
        for (int i = 0; i < depth; ++i)
        {
            int p = Selected[i];
            selectedClasses[((p / Grid.Size) & 1) * 2 + (p & 1)]++;
        }
        int[] availableClasses = new int[4];
        for (int i = 0; i < count; ++i)
        {
            int p = candidates[i].Point;
            availableClasses[((p / Grid.Size) & 1) * 2 + (p & 1)]++;
        }
        int[] usedResidues = new int[4];
        for (int d = 1; d <= Grid.DistanceCount; ++d)
            if (used.Has(d)) ++usedResidues[Grid.DistanceResidue[d]];
        int[] totalCapacity = new int[4];
        for (int d = 1; d <= Grid.DistanceCount; ++d)
            ++totalCapacity[Grid.DistanceResidue[d]];
        int[] allocation = new int[4];
        return EnumerateResidueAllocations(0, needed, selectedClasses,
            availableClasses, usedResidues, totalCapacity, allocation);
    }

    private bool EnumerateResidueAllocations(int cls, int remaining, int[] selected,
        int[] available, int[] used, int[] capacity, int[] allocation)
    {
        if (cls == 3)
        {
            if (remaining < 0 || remaining > available[cls]) return false;
            allocation[cls] = remaining;
            int[] pairs = new int[4];
            for (int a = 0; a < 4; ++a)
                for (int b = a; b < 4; ++b)
                {
                    int amount = a == b ? allocation[a] * (allocation[a] - 1) / 2
                                        : allocation[a] * allocation[b];
                    int residue = ((a / 2) ^ (b / 2)) + ((a & 1) ^ (b & 1));
                    pairs[residue & 3] += amount;
                }
            for (int a = 0; a < 4; ++a)
                for (int b = 0; b < 4; ++b)
                {
                    int residue = ((a / 2) ^ (b / 2)) + ((a & 1) ^ (b & 1));
                    pairs[residue & 3] += selected[a] * allocation[b];
                }
            for (int r = 0; r < 4; ++r)
                if (used[r] + pairs[r] > capacity[r]) return false;
            return true;
        }
        int max = Math.Min(available[cls], remaining);
        for (int value = 0; value <= max; ++value)
        {
            allocation[cls] = value;
            if (EnumerateResidueAllocations(cls + 1, remaining - value, selected,
                available, used, capacity, allocation)) return true;
        }
        return false;
    }

    // Color the compatibility graph. Every simultaneously addable set is a
    // clique, and every clique needs one distinct color per vertex. Greedy
    // coloring is an upper bound, so a failed bound is a safe prune.
    private bool EnoughCompatible(Candidate[] candidates, int count, Mask used, int needed)
    {
        if (count < needed) return false;
        bool[,] compatible = new bool[count, count];
        int[] degree = new int[count];
        for (int i = 0; i < count; ++i)
            for (int j = i + 1; j < count; ++j)
            {
                int d = Grid.Distance[candidates[i].Point][candidates[j].Point];
                bool ok = !candidates[i].Links.Intersects(candidates[j].Links)
                       && !used.Has(d)
                       && !candidates[i].Links.Has(d)
                       && !candidates[j].Links.Has(d);
                compatible[i, j] = compatible[j, i] = ok;
                if (ok) { ++degree[i]; ++degree[j]; }
            }
        int[] order = Enumerable.Range(0, count).OrderByDescending(i => degree[i]).ToArray();
        int[] colors = Enumerable.Repeat(-1, count).ToArray();
        int colorCount = 0;
        foreach (int vertex in order)
        {
            int color = 0;
            while (true)
            {
                bool blocked = false;
                for (int j = 0; j < count; ++j)
                    if (colors[j] == color && compatible[vertex, j]) { blocked = true; break; }
                if (!blocked) break;
                ++color;
            }
            colors[vertex] = color;
            colorCount = Math.Max(colorCount, color + 1);
            if (colorCount >= needed) return true;
        }
        return false;
    }

    private void SortByRarity(Candidate[] candidates, int count, int depth)
    {
        int touchedCount = 0;
        for (int i = 0; i < count; ++i)
        {
            int[] row = Grid.Distance[candidates[i].Point];
            for (int j = 0; j < depth; ++j)
            {
                int d = row[Selected[j]];
                if (frequency[d]++ == 0) touched[touchedCount++] = d;
            }
        }
        for (int i = 0; i < count; ++i)
        {
            int[] row = Grid.Distance[candidates[i].Point];
            int priority = 0;
            for (int j = 0; j < depth; ++j)
            {
                int d = row[Selected[j]];
                priority += 100000 / frequency[d] + Grid.Weight[d];
            }
            candidates[i].Priority = priority;
        }
        for (int i = 0; i < touchedCount; ++i) frequency[touched[i]] = 0;
        Array.Sort(candidates, 0, count, RarityOrder.Instance);
    }

    private sealed class RarityOrder : System.Collections.Generic.IComparer<Candidate>
    {
        public static readonly RarityOrder Instance = new RarityOrder();
        public int Compare(Candidate a, Candidate b)
        {
            int result = b.Priority.CompareTo(a.Priority);
            return result != 0 ? result : a.Point.CompareTo(b.Point);
        }
    }

    private void Visit(int depth, int count, Mask used)
    {
        ++Work;
        ++depths[depth];
        Record(depth);
        if (Found || Checkpoint()) return;
        int need = Target - depth;
        if (count < need)
        {
            ++sizePrunes;
            return;
        }
        Candidate[] candidates = levels[depth];
        if (!EnoughDistances(candidates, count, used, targetPairs - depth * (depth - 1) / 2))
        {
            ++distancePrunes;
            return;
        }
        if ((pruningMode & 1) != 0 &&
            !ResidueCapacity(candidates, count, used, need, depth))
        {
            ++distancePrunes;
            return;
        }
        if ((pruningMode & 2) != 0 &&
            !EnoughCompatible(candidates, count, used, need))
        {
            ++distancePrunes;
            return;
        }
        SortByRarity(candidates, count, depth);
        if (need == 1)
        {
            Selected[depth] = candidates[0].Point;
            ++Work;
            ++depths[depth + 1];
            Record(depth + 1);
            return;
        }
        for (int i = 0; i <= count - need; ++i)
        {
            Mask nextUsed;
            int childCount = BuildChild(depth, count, i, used, out nextUsed);
            Visit(depth + 1, childCount, nextUsed);
            if (Found || Stopped) return;
        }
    }

    private int BuildChild(int depth, int count, int i, Mask used, out Mask nextUsed)
    {
        Candidate[] candidates = levels[depth], children = levels[depth + 1];
        Candidate chosen = candidates[i];
        Selected[depth] = chosen.Point;
        nextUsed = used;
        nextUsed.Merge(chosen.Links);
        int[] row = Grid.Distance[chosen.Point];
        int length = 0;
        for (int j = i + 1; j < count; ++j)
        {
            Candidate other = candidates[j];
            if (other.Links.Intersects(chosen.Links)) continue;
            int d = row[other.Point];
            if (nextUsed.Has(d) || other.Links.Has(d)) continue;
            other.Links.Add(d);
            children[length++] = other;
        }
        return length;
    }

    // Sample the size of the actual pruned tree. All direct children are
    // counted; only the number of their descendants needs an importance weight.
    private double SampleTree(int depth, int count, Mask used, Random rng, bool sampleMask)
    {
        ++Work;
        int need = Target - depth;
        // Independently model the C++ mask tree for the wall-clock forecast.
        // A child eliminated by the parent's candidate popcount is never visited.
        if (sampleMask && depth > 1 && count < need) return 0;
        if (sampleMask)
        {
            Mask links = new Mask();
            for (int i = 0; i < count; ++i)
                links.Merge(levels[depth][i].Links);
            if (links.Count() < depth * need) return 1;
        }
        if (count < need || !EnoughDistances(levels[depth], count, used,
                                              targetPairs - depth*(depth-1)/2))
            return 1;
        SortByRarity(levels[depth], count, depth);
        if (need == 1)
        {
            Selected[depth] = levels[depth][0].Point;
            if (!Found) Record(Target);
            return 2;
        }
        int k = count - need + 1;
        Mask nextUsed;
        if (k <= 10 || depth >= Target-5)
        {
            double exactSum = 1;
            for (int i = 0; i < k; ++i)
            {
                int childCount = BuildChild(depth, count, i, used, out nextUsed);
                exactSum += SampleTree(depth+1, childCount, nextUsed, rng, sampleMask);
            }
            return exactSum;
        }
        int draws = Math.Max(1, Math.Min(8, Target-depth-4));
        int chosen = rng.Next(k);
        if (rng.NextDouble() >= 0.1)
            for (int j = 1; j < draws; ++j) chosen = Math.Min(chosen, rng.Next(k));
        double p = 0.1/k + 0.9 * (Math.Pow((k-chosen)/(double)k, draws)
                                     - Math.Pow((k-chosen-1)/(double)k, draws));
        int length = BuildChild(depth, count, chosen, used, out nextUsed);
        // For mask, some k possible branches have zero child visits. Estimate
        // their entire contribution directly, without a negative residual.
        double estimate = SampleTree(depth+1, length, nextUsed, rng, sampleMask);
        return sampleMask ? 1+estimate/p : 1+k+(estimate-1)/p;
    }

    public void Sample(int seed, int blocks, int samples, bool sampleMask)
    {
        var rng = new Random(seed);
        for (int b = 0; b < blocks; ++b)
        {
            double sum = 0;
            for (int j = 0; j < samples; ++j)
                for (int r = 0; r <= (Grid.Size-1)/2; ++r)
                    sum += SampleTree(1, SetupAnchor(r), new Mask(), rng, sampleMask);
            Console.WriteLine("block\t{0}\t{1}\t{2:R}", b, Work, sum/samples);
        }
    }

    // Exactly r points outside the supplied target-size set. Each candidate
    // target has a unique intersection with that set.
    public void Shell(int[] center, int r)
    {
        int kept = Target-r;
        bool[] outside = Enumerable.Repeat(true, Grid.Count).ToArray();
        foreach (int p in center) outside[p] = false;
        long subsets = 0, legal = 0;
        for (int bits = 1; bits < (1 << Target); ++bits)
        {
            int depth = 0;
            for (int j = 0; j < Target; ++j)
                if ((bits & (1 << j)) != 0) Selected[depth++] = center[j];
            if (depth != kept) continue;
            ++subsets;
            Mask used = new Mask();
            bool valid = true;
            for (int i = 0; i < depth && valid; ++i)
                for (int j = 0; j < i; ++j)
                {
                    int d = Grid.Distance[Selected[i]][Selected[j]];
                    if (used.Has(d)) { valid = false; break; }
                    used.Add(d);
                }
            if (!valid) continue;
            ++legal;
            ExtendCore(depth, outside, used);
            if (Found || Stopped) break;
        }
        Console.WriteLine("shell\t{0:F6}\t{1}\t{2}\t{3};{4};{5}",
            Clock.Elapsed.TotalSeconds, Work, r, subsets, legal,
            Found ? "found" : Stopped ? "stopped" : "exhausted");
    }

    private void ExtendCore(int depth, bool[] allowed, Mask used)
    {
        int count = 0;
        for (int p = 0; p < Grid.Count; ++p)
        {
            if (allowed != null && !allowed[p]) continue;
            Candidate c = new Candidate { Point = p };
            int j = 0;
            for (; j < depth; ++j)
            {
                int d = Grid.Distance[p][Selected[j]];
                if (d == 0 || used.Has(d) || c.Links.Has(d)) break;
                c.Links.Add(d);
            }
            if (j == depth) levels[depth][count++] = c;
        }
        Visit(depth, count, used);
    }

    public void Cores(string path, bool interior)
    {
        bool[] allowed = interior ? Enumerable.Range(0, Grid.Count)
            .Select(p => p/Grid.Size > 0 && p/Grid.Size < Grid.Size-1).ToArray() : null;
        foreach (string line in File.ReadLines(path))
        {
            int[] core = line.Split(',').Select(int.Parse).ToArray();
            Array.Copy(core, Selected, core.Length);
            Mask used = new Mask();
            for (int i = 0; i < core.Length; ++i)
                for (int j = 0; j < i; ++j)
                {
                    int d = Grid.Distance[core[i]][core[j]];
                    if (d == 0 || used.Has(d)) throw new ArgumentException("invalid core");
                    used.Add(d);
                }
            ExtendCore(core.Length, allowed, used);
            if (Found || Stopped) break;
            ++rootsDone;
        }
        Emit("done");
    }
}

// Independent enumerator for the small regression: increasing point IDs over
// the full grid, no symmetry or distance-union cut, explicit distance counts.
sealed class Reference : Worker
{
    private readonly int[][] candidates;
    private readonly bool[] used, newLinks;

    public Reference(Grid grid, int target, double seconds=0, string stopFile="-")
        : base(grid, target, seconds, stopFile, 0, 2)
    {
        candidates = Enumerable.Range(0, target + 1)
            .Select(_ => new int[grid.Count]).ToArray();
        used = new bool[grid.DistanceCount + 1];
        newLinks = new bool[used.Length];
    }

    public override void Run()
    {
        for (int p = 0; p < Grid.Count; ++p) candidates[0][p] = p;
        Visit(0, Grid.Count);
    }

    public void RunShell(int[] center, int replacements)
    {
        var excluded = new bool[Grid.Count];
        foreach (int p in center) excluded[p] = true;
        long legalCores = 0;
        ChooseCore(center, excluded, 0, 0, Target-replacements, ref legalCores);
        Console.WriteLine("reference_shell\t{0:F6}\t{1}\t{2}\t{3};{4}",
            Clock.Elapsed.TotalSeconds, Work, replacements, legalCores,
            Found ? "found" : Stopped ? "stopped" : "exhausted");
    }

    public void RunCores(string path, bool interior)
    {
        int completed = 0;
        foreach (string line in File.ReadLines(path))
        {
            int[] core = line.Split(',').Select(int.Parse).ToArray();
            Array.Clear(used, 0, used.Length);
            for (int i = 0; i < core.Length; ++i)
            {
                int p = Selected[i] = core[i];
                if (!CanAdd(p, i)) throw new ArgumentException("invalid reference core");
                for (int j = 0; j < i; ++j) used[Grid.Distance[p][Selected[j]]] = true;
            }
            int count = 0;
            for (int p = 0; p < Grid.Count; ++p)
                if ((!interior || (p >= Grid.Size && p < Grid.Count-Grid.Size)) &&
                    Array.IndexOf(core, p) < 0 && CanAdd(p, core.Length))
                    candidates[core.Length][count++] = p;
            Visit(core.Length, count);
            if (Found || Stopped) break;
            ++completed;
        }
        Console.WriteLine("cores\t{0:F6}\t{1}\t{2}\t{3}", Clock.Elapsed.TotalSeconds,
            Work, completed, Found ? "found" : Stopped ? "stopped" : "exhausted");
    }

    private bool CanAdd(int p, int depth)
    {
        int[] row = Grid.Distance[p];
        int j = 0;
        for (; j < depth; ++j)
        {
            int d = row[Selected[j]];
            if (used[d] || newLinks[d]) break;
            newLinks[d] = true;
        }
        bool legal = j == depth;
        while (j > 0) newLinks[row[Selected[--j]]] = false;
        return legal;
    }

    private void ChooseCore(int[] center, bool[] excluded, int first, int depth, int keep,
                            ref long legalCores)
    {
        if (depth == keep)
        {
            ++legalCores;
            int count = 0;
            for (int p = 0; p < Grid.Count; ++p)
                if (!excluded[p] && CanAdd(p, depth)) candidates[depth][count++] = p;
            Visit(depth, count);
            return;
        }
        for (int i = first; i <= center.Length-(keep-depth); ++i)
        {
            int p = center[i];
            if (!CanAdd(p,depth)) continue;
            Selected[depth] = p;
            int[] row = Grid.Distance[p];
            for (int j = 0; j < depth; ++j) used[row[Selected[j]]] = true;
            ChooseCore(center, excluded, i+1, depth+1, keep, ref legalCores);
            if (Found || Stopped) return;
            for (int j = 0; j < depth; ++j) used[row[Selected[j]]] = false;
        }
    }

    private void Visit(int depth, int count)
    {
        ++Work;
        Record(depth);
        if (Found || Checkpoint()) return;
        int[] current = candidates[depth], children = candidates[depth + 1];
        for (int i = 0; i <= count - (Target - depth); ++i)
        {
            int p = current[i];
            Selected[depth] = p;
            int[] row = Grid.Distance[p];
            for (int k = 0; k < depth; ++k) used[row[Selected[k]]] = true;
            int length = depth + 1;
            int childCount = 0;
            for (int j = i + 1; j < count; ++j)
            {
                int q = current[j];
                    if (CanAdd(q, length)) children[childCount++] = q;
            }
            Visit(length, childCount);
            if (Found || Stopped) return;
            for (int k = 0; k < depth; ++k) used[row[Selected[k]]] = false;
        }
    }
}

sealed class Greedy : Worker
{
    private readonly Random random;
    private readonly string trace;
    private readonly long[] histogram;

    public Greedy(Grid grid, int target, double seconds, string stopFile,
                  long limit, double interval, int seed, string trace)
        : base(grid, target, seconds, stopFile, limit, interval)
    {
        random = new Random(seed);
        this.trace = trace;
        histogram = new long[target + 1];
    }

    protected override string Details() { return string.Join(",", histogram); }

    public override void Run()
    {
        int[] order = Enumerable.Range(0, Grid.Count).ToArray();
        using (var stream = new BufferedStream(
            new GZipStream(File.Create(trace), CompressionMode.Compress), 65536))
        {
            while (!Found && !Checkpoint())
            {
                int count = 0;
                Mask used = new Mask();
                for (int i = 0; i < order.Length; ++i)
                {
                    // A lazy Fisher-Yates shuffle generates a uniform random order.
                    int pick = random.Next(i, order.Length);
                    int p = order[pick];
                    order[pick] = order[i];
                    order[i] = p;
                    int[] row = Grid.Distance[p];
                    Mask next = used;
                    int k = 0;
                    for (; k < count; ++k)
                    {
                        int d = row[Selected[k]];
                        if (next.Has(d)) break;
                        next.Add(d);
                    }
                    if (k != count) continue;
                    Selected[count++] = p;
                    used = next;
                    if (count == Target) break;
                }
                ++Work;
                ++histogram[count];
                stream.WriteByte((byte)count);
                Record(count);
            }
        }
    }
}

sealed class Anneal : Worker
{
    private readonly Random random;
    private readonly bool[] occupied;
    private readonly int[] counts;
    private readonly int[] oldLinks, newLinks;
    private readonly double[] acceptance = new double[128];
    private readonly int strategy;
    private readonly int[] seedPoints, bestState;
    private int score, minimum = int.MaxValue;
    private long cycles;

    public Anneal(Grid grid, int target, double seconds, string stopFile,
                  long limit, double interval, int seed, int strategy, int[] seedPoints = null)
        : base(grid, target, seconds, stopFile, limit, interval)
    {
        random = new Random(seed);
        occupied = new bool[grid.Count];
        counts = new int[grid.DistanceCount + 1];
        oldLinks = new int[target];
        newLinks = new int[target];
        this.strategy = strategy;
        this.seedPoints = seedPoints;
        bestState = new int[target];
    }

    protected override string Details() { return minimum + ";" + cycles; }

    public override void Run()
    {
        while (!Found && !Checkpoint())
        {
            ++cycles;
            Initialize();
            if (seedPoints != null) Consider();
            int stageLength = strategy % 3 == 0 ? 2048 : strategy % 3 == 1 ? 8192 : 32768;
            for (int stage = 0; stage < 32 && !Found && !Stopped; ++stage)
            {
                double temperature = (1.5 + 0.25 * (strategy % 4)) * Math.Pow(0.09, stage / 31.0);
                for (int delta = 1; delta < acceptance.Length; ++delta)
                    acceptance[delta] = Math.Exp(-delta / temperature);
                for (int move = 0; move < stageLength; ++move)
                {
                    if (Checkpoint()) break;
                    Move();
                    ++Work;
                    Consider();
                    if (Found) break;
                }
            }
        }
    }

    private void Consider()
    {
        if (score >= minimum) return;
        minimum = score;
        if (seedPoints == null) Emit("minimum");
        else
        {
            Array.Copy(Selected, bestState, Target);
            Console.WriteLine("candidate\t{0:F6}\t{1}\t{2}\t{3};{4}",
                Clock.Elapsed.TotalSeconds, Work, Best, score, string.Join(",", Selected));
        }
        if (minimum == 0) Record(Target);
    }

    private void Initialize()
    {
        Array.Clear(occupied, 0, occupied.Length);
        Array.Clear(counts, 0, counts.Length);
        score = 0;
        for (int i = 0; i < Target; ++i)
        {
            int p;
            if (seedPoints != null && cycles % 4 == 1 && i < seedPoints.Length)
                p = seedPoints[i];
            else if (seedPoints != null && cycles % 4 == 3 && i < Target - 2
                     && !occupied[bestState[i]])
                p = bestState[i];
            else
                do { p = random.Next(Grid.Count); } while (occupied[p]);
            occupied[p] = true;
            Selected[i] = p;
            for (int j = 0; j < i; ++j)
            {
                int previous = counts[Grid.Distance[p][Selected[j]]]++;
                score += seedPoints == null ? Math.Min(previous, 1) : previous;
            }
        }
    }

    private void Move()
    {
        int index = random.Next(Target);
        int p;
        do { p = random.Next(Grid.Count); } while (occupied[p]);
        int old = Selected[index];
        int[] oldRow = Grid.Distance[old], newRow = Grid.Distance[p];
        int reduction = 0, increase = 0;
        for (int i = 0; i < Target; ++i)
        {
            if (i == index) continue;
            int d = oldLinks[i] = oldRow[Selected[i]];
            int remaining = --counts[d];
            reduction += seedPoints == null ? Math.Min(remaining, 1) : remaining;
            newLinks[i] = newRow[Selected[i]];
        }
        for (int i = 0; i < Target; ++i)
        {
            if (i == index) continue;
            int previous = counts[newLinks[i]]++;
            increase += seedPoints == null ? Math.Min(previous, 1) : previous;
        }
        int delta = increase - reduction;
        if (delta <= 0 || (delta < acceptance.Length && random.NextDouble() < acceptance[delta]))
        {
            score += delta;
            occupied[old] = false;
            occupied[p] = true;
            Selected[index] = p;
            return;
        }
        for (int i = 0; i < Target; ++i)
        {
            if (i == index) continue;
            --counts[newLinks[i]];
            ++counts[oldLinks[i]];
        }
    }
}

// Repair a legal core by searching for replacement points in the full grid.
// The banks include 13-point cores so an isolated 14-point set can be left.
sealed class Neighborhood : Worker
{
    private readonly Random random;
    private readonly int[] seed, order, added, links;
    private readonly Candidate[][] levels;
    private readonly int[][][] bank = new int[2][][];
    private readonly ulong[][] keys = new ulong[2][];
    private readonly int[] filled = new int[2];
    private int minimum = int.MaxValue;
    private long neighborhoods, budgetEnd, insertions;

    public Neighborhood(Grid g, int target, double seconds, string stop, long limit,
                        double interval, int randomSeed, int[] seed)
        : base(g, target, seconds, stop, limit, interval)
    {
        this.seed = seed;
        random = new Random(randomSeed);
        order = Enumerable.Range(0, g.Count).ToArray();
        levels = Enumerable.Range(0, Target).Select(_ => new Candidate[g.Count]).ToArray();
        added = new int[g.DistanceCount+1];
        links = new int[Target];
        for (int i = 0; i < bank.Length; ++i)
        {
            bank[i] = Enumerable.Range(0, 64).Select(_ => new int[Target-2+i]).ToArray();
            keys[i] = new ulong[bank[i].Length];
        }
    }

    protected override string Details() { return minimum + ";" + neighborhoods + ";" + insertions; }

    private void Keep(int depth, int slot)
    {
        // Order-independent fingerprint only controls heuristic bank diversity.
        ulong key = 0;
        for (int j = 0; j < depth; ++j)
        {
            ulong v = (ulong)(Selected[j]+1) * 11400714819323198485UL;
            key ^= (v ^ (v >> 27)) * 13787848793156543929UL;
        }
        int size = filled[slot];
        if (Array.IndexOf(keys[slot], key, 0, size) >= 0) return;
        int pos = size < bank[slot].Length ? filled[slot]++ : random.Next(size);
        keys[slot][pos] = key;
        Array.Copy(Selected, bank[slot][pos], depth);
    }

    private void InsertEverywhere(int depth, Mask used)
    {
        ++insertions;
        for (int p = 0; p < Grid.Count; ++p)
        {
            int cost = 0, length = 0;
            int[] row = Grid.Distance[p];
            for (int j = 0; j < depth; ++j)
            {
                int d = row[Selected[j]];
                if (d == 0) break;
                links[length++] = d;
                cost += added[d]++ + (used.Has(d) ? 1 : 0);
                if (cost >= minimum) break;
            }
            bool better = length == depth && cost < minimum;
            while (length > 0) --added[links[--length]];
            if (!better) continue;
            minimum = cost;
            Selected[depth] = p;
            Console.WriteLine("candidate\t{0:F6}\t{1}\t{2}\t{3};{4}",
                Clock.Elapsed.TotalSeconds, Work, Best, cost, string.Join(",", Selected));
            if (cost == 0) { Record(Target); return; }
        }
    }

    private void Explore(int depth, int count, Mask used)
    {
        ++Work;
        if (Checkpoint()) return;
        if (depth == Target-1)
        {
            Keep(depth, 1);
            InsertEverywhere(depth, used);
            return;
        }
        if (depth == Target-2 && random.Next(4) == 0) Keep(depth, 0);
        Candidate[] list = levels[depth], children = levels[depth+1];
        for (int i = 0; i <= count-(Target-1-depth); ++i)
        {
            Candidate pick = list[i];
            Selected[depth] = pick.Point;
            Mask next = used;
            next.Merge(pick.Links);
            int length = 0;
            int[] row = Grid.Distance[pick.Point];
            for (int j = i+1; j < count; ++j)
            {
                Candidate c = list[j];
                int d = row[c.Point];
                if (c.Links.Intersects(pick.Links) || next.Has(d) || c.Links.Has(d)) continue;
                c.Links.Add(d);
                children[length++] = c;
            }
            Explore(depth+1, length, next);
            if (Found || Stopped || Work >= budgetEnd) return;
        }
    }

    public override void Run()
    {
        while (!Found && !Stopped)
        {
            ++neighborhoods;
            int slot = random.Next(3) == 0 ? 0 : 1;
            int[] core = filled[slot] == 0 || neighborhoods % 50 == 1
                ? seed : bank[slot][random.Next(filled[slot])];
            Array.Copy(core, Selected, core.Length);
            int depth = neighborhoods == 1 ? core.Length : random.Next(4, core.Length);
            Mask used = new Mask();
            for (int i = 0; i < depth; ++i)
            {
                int swap = random.Next(i, core.Length);
                int p = Selected[swap];
                Selected[swap] = Selected[i];
                Selected[i] = p;
                for (int j = 0; j < i; ++j) used.Add(Grid.Distance[p][Selected[j]]);
            }
            int count = 0;
            for (int i = 0; i < Grid.Count; ++i)
            {
                int swap = random.Next(i, Grid.Count);
                int p = order[swap];
                order[swap] = order[i];
                order[i] = p;
                Candidate c = new Candidate { Point = p };
                int j = 0;
                for (; j < depth; ++j)
                {
                    int d = Grid.Distance[p][Selected[j]];
                    if (d == 0 || used.Has(d) || c.Links.Has(d)) break;
                    c.Links.Add(d);
                }
                if (j == depth) levels[depth][count++] = c;
            }
            budgetEnd = Work + random.Next(2000, 12000);
            Explore(depth, count, used);
        }
    }
}

// Minimize equal edge-pairs by moving one point to a low-cost site. Briefly
// forbid returns to a vacated site and increase weights on persistent clashes.
sealed class Tabu : Worker
{
    private readonly Random rng;
    private readonly int[] start, elite, counts, weights, scratch, touched, blame, sites;
    private readonly long[] forbidden;
    private readonly bool[] occupied;
    private readonly int variant;
    private int score, minimum = int.MaxValue;
    private long cycles, trials;

    public Tabu(Grid g, int target, double seconds, string stop, long limit,
                double interval, int seed, int variant, int[] start)
        : base(g,target,seconds,stop,limit,interval)
    {
        this.start = start;
        this.variant = variant;
        rng = new Random(seed);
        elite = new int[target];
        counts = new int[g.DistanceCount+1];
        weights = new int[counts.Length];
        scratch = new int[counts.Length];
        touched = new int[target];
        blame = new int[target];
        sites = Enumerable.Range(0,g.Count).ToArray();
        forbidden = new long[g.Count];
        occupied = new bool[g.Count];
    }

    protected override string Details() { return minimum + ";" + cycles + ";" + trials; }

    private void Restart()
    {
        ++cycles;
        int[] source = cycles % 5 == 1 ? start : elite;
        int retain = cycles == 1 ? start.Length : cycles % 5 == 0 ? 0
                       : rng.Next(5,Math.Min(Target,source.Length)+1);
        Array.Copy(source,Selected,source.Length);
        Array.Clear(occupied,0,occupied.Length);
        Array.Clear(forbidden,0,forbidden.Length);
        Array.Clear(counts,0,counts.Length);
        for (int d=0; d<weights.Length; ++d) weights[d]=8;
        score = 0;
        for (int i=0; i<Target; ++i)
        {
            int p;
            if (i<retain)
            {
                int j = rng.Next(i,source.Length);
                p = Selected[j];
                Selected[j] = Selected[i];
            }
            else do { p=rng.Next(Grid.Count); } while (occupied[p]);
            occupied[p]=true;
            Selected[i]=p;
            for (int j=0; j<i; ++j) score += counts[Grid.Distance[p][Selected[j]]]++;
        }
        Consider();
    }

    private void Consider()
    {
        if (score >= minimum) return;
        minimum = score;
        Array.Copy(Selected,elite,Target);
        Console.WriteLine("candidate\t{0:F6}\t{1}\t{2}\t{3};{4}",
            Clock.Elapsed.TotalSeconds, Work, Best, score, string.Join(",",Selected));
        if (score==0) Record(Target);
    }

    private int ChoosePoint()
    {
        if (rng.Next(5)==0) return rng.Next(Target);
        Array.Clear(blame,0,Target);
        int total = 0;
        for (int i=0; i<Target; ++i)
            for (int j=0; j<i; ++j)
            {
                int d=Grid.Distance[Selected[i]][Selected[j]];
                int cost=(counts[d]-1)*weights[d];
                blame[i]+=cost;
                blame[j]+=cost;
                total+=2*cost;
            }
        int pick=rng.Next(total);
        for (int i=0; i<Target; ++i)
            if ((pick -= blame[i]) < 0) return i;
        throw new InvalidOperationException("empty conflict list");
    }

    private void Step()
    {
        int i=ChoosePoint(), old=Selected[i];
        int[] row=Grid.Distance[old];
        for (int j=0; j<Target; ++j)
            if (j!=i) score -= --counts[row[Selected[j]]];
        int bestCost=int.MaxValue, chosen=old;
        int draws=variant%3==0 ? 48 : variant%3==1 ? 128 : Grid.Count;
        for (int k=0; k<draws; ++k)
        {
            int swap=rng.Next(k,Grid.Count), p=sites[swap];
            sites[swap]=sites[k];
            sites[k]=p;
            if (occupied[p] || forbidden[p]>Work) continue;
            ++trials;
            int cost=0, len=0;
            row=Grid.Distance[p];
            for (int j=0; j<Target; ++j)
            {
                if (j==i) continue;
                int d=row[Selected[j]];
                touched[len++]=d;
                cost+=(counts[d]+scratch[d]++)*weights[d];
                if (cost>=bestCost) break;
            }
            if (cost<bestCost) { bestCost=cost; chosen=p; }
            while (len>0) --scratch[touched[--len]];
        }
        row=Grid.Distance[chosen];
        for (int j=0; j<Target; ++j)
            if (j!=i) score += counts[row[Selected[j]]]++;
        occupied[old]=false;
        occupied[chosen]=true;
        forbidden[old]=Work+3+rng.Next(11);
        Selected[i]=chosen;
        Consider();
    }

    public override void Run()
    {
        while (!Found && !Stopped)
        {
            Restart();
            int length=variant%2==0 ? 1024 : 4096;
            for (int k=0; k<length && !Found; ++k)
            {
                if (Checkpoint()) break;
                Step();
                ++Work;
                if (k%32==31)
                    for (int d=1; d<weights.Length; ++d)
                        if (counts[d]>1 && weights[d]<40) ++weights[d];
            }
        }
    }
}

static class Program
{
    public static void Main(string[] args)
    {
        CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
        string mode = args[0];
        var grid = new Grid(int.Parse(args[1]));
        int target = int.Parse(args[2]);
        if (grid.DistanceCount >= 192 || target < 2 || target >= grid.Count)
            throw new ArgumentException("unsupported grid or target");
        double seconds = double.Parse(args[3]);
        string stopFile = args[4];
        long limit = long.Parse(args[5]);
        double interval = double.Parse(args[6]);
        Worker worker;
        switch (mode)
        {
            case "sample-mask":
            case "sample":
                var tree = new Branch(grid, target, 0, "-", 0, 0, 0, 1);
                tree.Sample(int.Parse(args[7]), int.Parse(args[8]), int.Parse(args[9]),
                            mode == "sample-mask");
                return;
            case "shell":
                var local = new Branch(grid, target, seconds, stopFile, limit, interval, 0, 1);
                local.Shell(args[8].Split(',').Select(int.Parse).ToArray(), int.Parse(args[7]));
                return;
            case "cores":
                var cores = new Branch(grid, target, seconds, stopFile, limit, interval, 0, 1);
                cores.Cores(args[7], args.Length > 8 && args[8] == "interior");
                return;
            case "reference-cores":
                new Reference(grid, target, seconds, stopFile).RunCores(args[7], args.Length > 8 && args[8] == "interior");
                return;
            case "reference-shell":
                var reference = new Reference(grid, target, seconds, stopFile);
                reference.RunShell(args[8].Split(',').Select(int.Parse).ToArray(), int.Parse(args[7]));
                return;
            case "branch":
                worker = new Branch(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), int.Parse(args[8]));
                break;
            case "branch-mod":
                worker = new Branch(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), int.Parse(args[8]), 1);
                break;
            case "branch-clique":
                worker = new Branch(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), int.Parse(args[8]), 2);
                break;
            case "branch-combo":
                worker = new Branch(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), int.Parse(args[8]), 3);
                break;
            case "reference":
                worker = new Reference(grid, target);
                break;
            case "greedy":
                worker = new Greedy(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), args[8]);
                break;
            case "anneal":
            case "repair":
                worker = new Anneal(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), int.Parse(args[8]),
                    mode == "repair" ? args[9].Split(',').Select(int.Parse).ToArray() : null);
                break;
            case "neighborhood":
                worker = new Neighborhood(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), args[8].Split(',').Select(int.Parse).ToArray());
                break;
            case "tabu":
                worker = new Tabu(grid, target, seconds, stopFile, limit, interval,
                    int.Parse(args[7]), int.Parse(args[8]), args[9].Split(',').Select(int.Parse).ToArray());
                break;
            default: throw new ArgumentException("unknown mode");
        }
        worker.Run();
        worker.Emit("done");
    }
}
