## TODO
- [x] 2 threads, bidirection
- [x] taiwan
- [x] why dijkstra faster than sequential a*?
    - A* spent lots of time calculating earth_distance (using Haversine formula)
- [x] multithread HDA* bidirectional? (`bidir_hda`)

## Oral Presentation Plan - What should be covered in your oral presentation?
- Your presentation should include the following components:

- `Title`: Parallel A* Search: Design and Performance Evaluation

- `Introduction / Motivation`: What problem are you solving and why is it important?
    - d

- `Problem statement`: A clear definition of the problem you aimed to solve.
    - d

- `Changes since proposal`: Briefly mention any changes made after your original proposal (if any).
    - d

- `Proposed solution`: Overview of your approach to the problem.

- `How parallelization is done`: Explain how you implemented parallelism, including your design decisions.
    - Do not simply state which programming model(s) you used. Your audience is interested in how you actually implemented parallelism and the reasoning behind your approach.
    
- `Challenges encountered`: Discuss any difficulties you faced, especially related to parallel programming.

- `Evaluation`
    - Description of the platform used for testing (e.g., CPU, GPU, thread count).
        - `CPU`: Intel Core i5-13600K (13th Gen, hybrid architecture)
            - 14 cores / 20 threads: 6 P-cores (with Hyper-Threading) + 8 E-cores
            - Max 5.1 GHz
            - Cache: L2 20 MiB, L3 24 MiB (shared)
            - 1 socket, 1 NUMA node
        - `Memory`: 32 GB
        - `GPU`: not used (CPU-only, Pthreads)
        - `OS`: Fedora Linux 44, kernel 6.19
        - `Compiler`: GCC 16.1, C++17, Release build (-O3)
        - `Thread counts tested`: 1, 2, 4, 6, 8, 14
        - `Dataset`: Taiwan OSM road network, 1.8M nodes / 3.5M edges, 20 queries × 3 repeats
        - `Note`: P ≤ 6 usually runs on P-cores; P = 8, 14 also uses slower E-cores (no explicit core pinning)
    - Evaluation based on parallelization metrics, such as speedup, scalability, efficiency, and load balancing.
    - Comparison to related work or baseline implementations.
        - Dijkstra (1 thread)
        - Sequential A* (1 thread)
        - Bidirectional A* (1, 2 threads)
        - Shared-Queue Parallel A* (1, 2, 4, 6, 8, 14 threads)
        - HDA* (1, 2, 4, 6, 8, 14 threads):
            - zobrist
            - abstract
            - azobrist
            - mixed

- `Related work`: Briefly summarize prior work and how yours differs or improves upon it.

- `Contributions of each member`: Clearly state who did what.

- `Conclusion`: Summarize your results and takeaways from the project.

- Make sure your slides are clear, concise, and visually organized. This is your opportunity to showcase your understanding of parallel programming and the effort you’ve put into your project.
