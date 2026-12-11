import type { Bounty } from "../api/types";

/**
 * The open bounties, one per kind of codebase surrender.AI buys. The mock backend serves
 * these as they are.
 *
 * Rewards are sized by how much work each bounty takes. A posted reward is a promise to
 * pay it, so don't change one without the founder's OK.
 */
export const BOUNTIES: Array<Omit<Bounty, "submission">> = [
  {
    id: "ooo-riscv-core",
    field: "Chip design",
    title: "Out-of-order RV64GC core that boots Linux",
    description:
      "Design a superscalar out-of-order RISC-V core in your own RTL, then prove it works: lockstep co-simulation, formal checks, coverage closure and a Linux boot on an FPGA. Ship the RTL, the testbenches, and the design and verification notes.",
    criteria: [
      "Your own synthesizable Verilog, SystemVerilog or VHDL for fetch, rename, issue, reorder and retirement, not generated from Chisel or HLS. List any reused arithmetic, memory or board IP with its license and revision.",
      "Implements RV64GC with M, S and U modes and Sv39, with fetch, rename and retirement at least 2 wide and 64 or more reorder entries. Include traces of dual retirement, a younger instruction issuing past a stalled older one, and a precise trap that squashes younger writes.",
      "Passes every applicable test in a pinned riscv-arch-test release for the core's full ISA and privilege configuration. Include the configuration, the results, the skips and directed tests for anything the suite doesn't cover.",
      "1 billion or more retired random instructions and every taken trap match a pinned Spike in lockstep, with zero mismatches. Include the seeds and the trap counts by cause.",
      "Passes the pinned riscv-formal checks for RV64IMC on every retirement port, with the other instructions mapped to lockstep tests. Bounded forward progress is proved outside reset and WFI, with the bound and the memory-response assumptions stated.",
      "Boots an unmodified upstream Linux kernel to a shell, in simulation and on an FPGA board. Include the UART logs.",
      "The Linux-booting bitstream runs at 50 MHz or higher and scores 4.0 CoreMark/MHz or higher under the CoreMark run rules. Include the validation output, compiler flags, clock constraints and post-route slack.",
      "Coverage bins and exclusions are frozen before the scored run, and include reorder-buffer wraparound, replay, recovery and precise traps. Every functional bin is hit, and reachable line, toggle and FSM coverage are each 95% or higher.",
      "Design notes cover each pipeline stage, the recovery paths and the alternatives you rejected. Verification notes include the plan and a log of every bug, with its root cause and the test that caught it.",
      "One command rebuilds and reruns everything with pinned tool versions.",
    ],
    rewardUsd: 15_000,
  },
  {
    id: "foc-motor-drive",
    field: "Embedded firmware and PCB design",
    title: "Sensorless motor drive: board and firmware, built and measured",
    description:
      "Design a three-phase drive for a named brushless motor on a 48 V bus at 20 A RMS per phase, write its field-oriented control firmware, build the board and measure it on the bench. Ship the native design files, the buildable source and the bench data.",
    criteria: [
      "Native KiCad or Altium project: schematics, a layout of 4 layers or more, a BOM with manufacturer part numbers, and fab outputs. Include the ERC report and the DRC report for the chosen fab's stackup and limits, with every waiver explained.",
      "At least 3 assembled boards, with photos and a bring-up log that lists every rework and its cause.",
      "Firmware builds from source with one command and a pinned toolchain. The binary's hash matches the one on the tested boards.",
      "Starts from rest against rated torque at 6 evenly spaced rotor angles, with no position sensor. Under rated torque, holds speed within 1% of the command at 5%, 10%, 25%, 50% and 100% of rated speed. An encoder is used for measurement only.",
      "Closed-loop current bandwidth of 1 kHz or more at -3 dB on both the d and q axes. Include the step and sweep data, operating point, PWM frequency and sample rate.",
      "At 25 °C ambient and 20 A RMS per phase, runs for 30 minutes or more and until the hottest point changes by less than 1 °C in 10 minutes. Include the cooling setup, thermal images, thermocouple logs and junction estimates against each part's limit.",
      "Inverter efficiency of 95% or higher at rated speed and torque, from total DC input, auxiliaries included, to three-phase output. Include simultaneous power analyzer readings and the measurement uncertainty.",
      "For overcurrent, phase short, undervoltage, overtemperature and stall, the trip threshold, maximum response time and safe output state are specified up front. Each trip is recorded against those limits on a current-limited fixture, and the board passes its checks afterwards.",
      "A conducted emissions pre-compliance scan, with the drive under load, meets the limit that applies to its declared use and class. Include the standard and edition, detector settings, setup photos, raw traces and worst margin.",
      "Design notes with the calculations behind the gate drive, current sensing, DC-link capacitors and layout, plus hardware-in-the-loop tests for the control code.",
    ],
    rewardUsd: 6_000,
  },
  {
    id: "gnss-antenna",
    field: "RF, antennas and electromagnetics",
    title: "Dual-band GNSS antenna with LNA, built and measured",
    description:
      "Design an active L1/L5 GNSS antenna, build it and measure it on a calibrated antenna range. Ship the native EM models, the fabrication files for the antenna and RF board, the measured reports and an EMC study.",
    criteria: [
      "Native full-wave model in CST, HFSS or openEMS, parameterized so the substrate, patch and feed regenerate from a script.",
      "At least 3 fabricated units, all measured, with the unit-to-unit spread reported.",
      "On all 3 units, return loss of 10 dB or better at the passive 50 Ω element feed across 1164-1189 MHz and 1559-1591 MHz. Include calibrated Touchstone files and the ground-plane dimensions.",
      "At 1176.45 MHz and 1575.42 MHz, each element has realized RHCP gain of 3 dBic or higher and axial ratio of 3 dB or lower at zenith. Include calibrated pattern cuts on the same ground plane, with the receive chain's gain removed.",
      "At each carrier, the phase-center offset in north, east and up from a marked reference point, and the phase-center variation in millimeters by azimuth and elevation. Include the calibration method and uncertainty.",
      "At each carrier, bare-LNA noise figure of 1.5 dB or lower and filtered-chain gain of 28 dB or higher, with the chain's noise figure reported. At 1064, 1289, 1459 and 1691 MHz, chain gain is 30 dB or more below the gain at the nearer carrier.",
      "An uncertainty budget for the gain, axial ratio and noise figure measurements.",
      "Modeled and measured return loss, resonances and polarized patterns overlaid on the same ground plane. Every gain or axial-ratio gap over 1 dB and every resonance shift over 1% is explained.",
      "A tolerance study with its fabrication tolerances, sampling distributions and seeds, and the simulated share of units that meet the RF limits. The 3 measured units are plotted against those distributions.",
      "EMC study: a calibrated radiated emissions scan of the powered unit, and in a shielded setup the LTE Band 13 uplink power at which L1 C/N0 drops by 1 dB, or the highest level tested if it never does.",
      "24 hours of live-sky logging against a named survey antenna on matched receivers, settings and cables, with the antenna positions swapped halfway. Report paired L1 and L5 C/N0 by satellite and elevation, including losses of lock.",
    ],
    rewardUsd: 6_000,
  },
  {
    id: "ragged-attention-kernel",
    field: "ML systems and kernels",
    title: "Faster forward and backward attention for packed sequences",
    description:
      "Write a CUDA or Triton kernel for attention over variable-length sequences packed without padding. Show it's correct, show it's faster than the best public backends on real hardware, and explain why. Ship the kernel, its framework integration and a systems design doc.",
    criteria: [
      "Forward and backward kernels in CUDA or Triton, built from a clean checkout with pinned compiler, driver and framework versions.",
      "Outputs and Q, K and V gradients match an FP64 reference in FP32, FP16 and BF16, at tolerances you state up front and justify from rounding error. Covers empty and length-1 sequences, tile boundaries, fully masked rows with zero output, and isolation between adjacent packed sequences.",
      "Directional derivatives on small cases match FP64 finite differences. A seeded fuzz suite of 10 million or more cases spans every shape, mask and dtype category. Include the case counts, maximum errors and replay seeds.",
      "On each of 2 named GPU generations, beats the fastest of the pinned public backends you name, on held-out batches whose lengths come from a public dataset split fixed before tuning. Total operator time, forward plus backward and any conversions, with the paired 95% confidence interval of the speedup above 1.0x.",
      "Peak device memory above the pre-call level is no higher than that baseline's on every scored workload, measured in fresh processes through backward.",
      "Benchmarks state warm-up, run count and variance, and rerun with one command. Raw timings are included.",
      "Profiler traces and a written analysis that accounts for the time that's left: memory traffic, occupancy, and achieved against theoretical throughput.",
      "Compute Sanitizer memcheck and racecheck run on forward and backward boundary cases on both GPUs, with zero memory errors and zero reported hazards in the logs.",
      "Integrated as a PyTorch or JAX op with autograd. A public model trained end to end with it meets a loss tolerance stated up front on each of 3 paired seeds, with the same minibatches and token budget as the baseline.",
      "Design doc covers the memory layout, scheduling and tiling, and at least 3 alternatives you measured and rejected, with numbers.",
    ],
    rewardUsd: 4_000,
  },
  {
    id: "gnss-denied-quadrotor",
    field: "Guidance, navigation and control",
    title:
      "GNSS-denied navigation and control for a quadrotor, proven in flight",
    description:
      "Write the state estimator and flight controller for an inspection quadrotor that keeps flying accurately when GNSS drops out. Prove it in Monte Carlo simulation and in logged flights. Ship the source, the logs and a set of worked guidance problems.",
    criteria: [
      "Estimator and controller source, written by you, running in real time on a named open flight controller. Report the measured worst-case loop time.",
      "Full derivation of the filter: states, error dynamics, measurement models and every Jacobian. A test checks each Jacobian against finite differences.",
      "Fuses IMU, barometer, magnetometer and GNSS. During outages, horizontal aiding comes from onboard visual odometry, optical flow with height, or ranges to surveyed features.",
      "1,000 independent Monte Carlo trials drawn from published bias, noise, misalignment and wind distributions. At fixed times, ensemble NEES and each sensor's pre-gate NIS pass dimension-correct bounds at a 5% familywise false-rejection rate.",
      "At hover, gain margin of 6 dB and phase margin of 45° or more for each of the roll, pitch and yaw rate loops with the other loops closed. Include the loop measurement points, flight-derived frequency responses, crossover frequencies and coherence plots.",
      "10 flights of a fixed inspection route at a commanded 5 m/s. With GNSS available, the route is tracked within 10 cm 3D RMS error against time-synced motion capture or an independent RTK receiver kept for scoring.",
      "GNSS input to the estimator is cut for 60 seconds on every scored flight. The largest growth in horizontal estimation error since the cut stays under 2% of the distance flown during the outage, against independent ground truth.",
      "GNSS jumps, magnetic disturbances and barometer spikes are injected through the onboard software test interface in flight. Detection and recovery stay within limits fixed before the flight, compared against a fault-free run.",
      "One command replays every flight log through the estimator and reproduces the onboard estimates.",
      "8 or more worked guidance problems that use the tested vehicle's measured limits, such as minimum-snap and time-optimal routes. Each has a derivation, a numerical trajectory and an independent feasibility check.",
    ],
    rewardUsd: 7_500,
  },
  {
    id: "pq-hybrid-tls",
    field: "Applied cryptography",
    title: "Post-quantum hybrid TLS 1.3 handshake, constant-time and attacked",
    description:
      "Implement ML-KEM-768 and ML-DSA-65 from the standards, use them in a TLS 1.3 handshake, test the compiled code on real hardware, then try to break your own work. Ship the implementation, the test suites and the attack writeups.",
    criteria: [
      "ML-KEM-768 (FIPS 203) and ML-DSA-65 (FIPS 204) written from the standards in C or Rust, without calling an existing implementation of either. Name the SHA-3, randomness and TLS components you use.",
      "Passes the public FIPS 203 and FIPS 204 vectors from a pinned NIST ACVP release and the pinned Wycheproof ML-KEM-768 and ML-DSA-65 suites. Include counts by operation, with a reason for every skip.",
      "Your ML-KEM-768 code negotiates X25519MLKEM768 as client and as server against pinned OpenSSL, BoringSSL and rustls builds. Your ML-DSA-65 code signs and verifies CertificateVerify against a peer that supports it. Include the negotiated parameters and call traces.",
      "A binary-level audit of every secret-handling routine on named x86-64 and AArch64 CPUs, at 2 optimization levels with 2 pinned toolchains. Each rejection-sampling branch you allow is justified, and no other secret-dependent branch, memory access or variable-latency instruction is left.",
      "10 million or more timings per secret-bearing operation on each target CPU, covering both key generators and valid and invalid decapsulation. Publish the input classes, raw timings and a decision rule fixed up front, and show that a deliberately leaky build trips the rule while the release build passes.",
      "Every primitive is cross-checked against a pinned independent implementation with identical test randomness, including invalid inputs and implicit rejection. Include seeded case counts by operation and state-transition coverage of the handshake.",
      "A Tamarin or ProVerif model of the handshake as implemented: group negotiation, both key-agreement inputs, transcript binding and CertificateVerify. It shows an honest completion trace, and proves session-key secrecy and server authentication under stated compromise assumptions.",
      "3 or more attacks on deliberately weakened local builds of your own code, such as a KyberSlash-style timing leak, a skipped re-encryption check and biased ML-DSA nonces. Each writeup shows what the attack recovers, with its code, and a regression test that fails on the weak build and passes on the submitted one.",
      "Matches or beats the median cycles per operation of a pinned final-standard portable C implementation of each primitive, on the same CPU with the same optimization settings and instruction sets. Raw runs included.",
      "A document that traces each step of the algorithms in FIPS 203 and FIPS 204 to the code and its tests.",
    ],
    rewardUsd: 5_000,
  },
  {
    id: "verified-raft",
    field: "Formal methods",
    title: "Verified Raft with membership changes, running on a real cluster",
    description:
      "Extend a machine-checked Raft in Coq, Lean 4 or Isabelle with single-server membership changes, prove the extension, then run the checked code on a real cluster. Ship the development, the reusable proof library and the notes.",
    criteria: [
      "Starts from your own machine-checked Raft or a named open one, with its license and revision. Everything you add is proved to the same standard.",
      "Client reads and writes are proved linearizable through server additions, removals and crash recovery, including a leader change with an uncommitted configuration. Snapshot recovery is covered if log compaction is on.",
      "The network model allows lost, duplicated, reordered and delayed messages, and nodes that crash and recover from disk.",
      "Liveness is proved once membership settles: a retried write eventually completes under a live quorum, fair scheduling and eventually bounded delivery. Any assumed leader stability is stated separately from what is proved about elections.",
      "No sorry, admit or Admitted. The full proof is rechecked with the pinned prover, and the axioms behind every top-level theorem are listed, with none beyond the prover's standard ones.",
      "The top-level theorems map the client API, failure model, membership rules and durability guarantees to named definitions. Every environmental assumption is listed.",
      "The deployed server is built from the checked definitions. The trusted storage, serialization, network and timer code is listed, and each interface is tested against its modeled behavior.",
      "Concurrent register reads and writes run for 24 hours on 5 hosts through recorded partitions, crashes, clock skew and server replacements. Include the full history with indeterminate calls, a passing linearizability check, and successful writes after each recovery.",
      "Sustains 5,000 acknowledged 256-byte writes per second for 10 minutes on 5 named hosts, persisted on a quorum before each reply. Report batching, client concurrency, storage, network round-trip time and p99 latency.",
      "All proofs build from source in under 4 hours on a named reference machine. Include the tool versions and the clean build log.",
      "Generic lemmas on quorums, logs and refinement are split into a documented library. The notes list every bug the proof found.",
    ],
    rewardUsd: 10_000,
  },
  {
    id: "oss-vulnerability-research",
    field: "Licensed vulnerability research",
    title:
      "3 vulnerabilities found, disclosed and fixed in a widely used library",
    description:
      "Audit and fuzz an open-source library that parses untrusted input, in an isolated environment you control and with explicit authorization. Take each finding through coordinated disclosure to a released fix. Ship the patched-code histories, the writeups, the fuzzing corpora and the audit report.",
    criteria: [
      "The target parses untrusted input and is in the official package repositories of 2 named Linux distributions. Include the dated policy or written permission that explicitly authorizes the work and names its scope.",
      "3 distinct findings that you were first to report in the named library, each confirmed by the maintainers with a CVE ID or a public advisory. Work you finished earlier counts once all 3 fixes have shipped.",
      "For each finding, link the upstream fix, the first released version that contains it and the merged regression test. Include the passing result on that release.",
      "A disclosure timeline for each finding that shows the embargo was kept.",
      "A writeup per finding: root cause, affected and fixed versions, how you found it and the impact the maintainers confirmed. Give the CVSS version, score and vector, with the reasons for each metric.",
      "Variant analysis: the same bug pattern searched across the codebase, with the query and the results.",
      "Evidence stops at a sanitizer trace and the merged regression test, for bugs that are already fixed and released. No exploit code.",
      "The fuzz harnesses accepted upstream or into OSS-Fuzz, a minimized corpus you can redistribute, and a reproducible coverage report for the agreed parser entry points, with exclusions and uncovered paths identified.",
      "An audit report with the threat model, the attack surface, the methods used and what you didn't cover.",
      "The source and the license or written permission for every artifact, third-party corpus material included. Nothing is under embargo, and everything is cleared for redistribution and training use.",
    ],
    rewardUsd: 5_000,
  },
  {
    id: "moving-object-picking",
    field: "Robotics control and planning",
    title: "Robot arm that picks moving objects, with full telemetry",
    description:
      "Write the motion planner and controller for a 6- or 7-axis arm that picks objects off a moving conveyor and places them among obstacles. Run it on real hardware and log everything. Ship the source, the telemetry and video synced to it.",
    criteria: [
      "Planner and controller source, written by you. Your own 1 kHz feedback controller runs on the named arm, with cycle times and deadline misses logged. Every replan delivers an updated trajectory within 50 ms of the new target state.",
      "Picks and places at least 190 of 200 consecutive objects moving at 0.5 m/s or faster, with poses and spacing drawn from a published seed. Every arrival counts, skips included, and a success means the released object rests inside the target zone with no intervention.",
      "Telemetry for every trial in MCAP or rosbag: joint positions, velocities and torques, commands, perception outputs and planner state.",
      "Video of every trial at 30 frames per second or faster. A shared timing event at the start and end of each run aligns video and telemetry within one frame.",
      "A script checks measured joint angles, speeds and torques against the arm's limits, and replays the swept arm and payload geometry against the calibrated cell. Only declared grasp and placement contacts are allowed.",
      "Places at least 45 of 50 objects at 70% and at 130% of nominal payload, within the arm's rating. The same scoring holds for held-out obstacle layouts and for speed changes mid-trial, drawn from a published range.",
      "The same code runs in simulation. System identification data is included and the sim-to-real gap is measured per joint.",
      "2 distinct baselines run on the same trial seeds with the same perception and compute budget: one that servos to a predicted intercept, and one that replans a collision-checked trajectory. Report success, cycle time and missed deadlines for each.",
      "Every failed trial has a root-cause analysis tied to its log.",
      "A second team with the same arm can rerun it: bill of materials, calibration procedure and a one-command launch.",
    ],
    rewardUsd: 7_500,
  },
  {
    id: "stiffened-panel-postbuckling",
    field: "Structural analysis and FEM",
    title:
      "Postbuckling analysis of a stiffened panel, validated blind against test",
    description:
      "Model a stiffened panel under compression through buckling, postbuckling and collapse, commit your predictions, then test a real specimen and compare. Ship the native models, the worked analysis and your conclusions.",
    criteria: [
      "Native model files for Abaqus, Ansys, Nastran, Code_Aster or CalculiX: mesh, materials, contact, boundary conditions and solver settings. Runs from a clean checkout.",
      "Geometric nonlinearity, with measured imperfections or documented fabrication bounds. The specimen's governing failure mechanism is modeled, and the material, joint and contact assumptions are justified against specimen data.",
      "Across 4 successive mesh refinements, buckling load, collapse load, collapse mode and gauge-averaged strain at a fixed shortening are tracked. The 2 finest meshes agree on the mode and within 2% on both loads.",
      "The element's bending response is verified against a reference case. Where hourglass control, damping or mass scaling is used, its energy share is reported, and reducing it leaves the collapse mode and load unchanged within the mesh error.",
      "3 named reference cases covering buckling, postbuckling and the modeled failure mechanism are run with the same elements and solution procedure. Each matches a response chosen up front within 2%.",
      "A blind validation: the model, the buckling-onset rule and the predicted failure mode are committed, with a dated hash, before the specimen is loaded. Onset is within 5%, peak load within 10% and the mode matches. Predicted load-shortening and gauge strains are overlaid on the raw records.",
      "Hand estimates of the buckling load and load paths. At every accepted step, platen and support resultants balance to 0.1% of peak compression.",
      "Sensitivity study over imperfection shape and amplitude, material scatter and boundary stiffness, showing which ones move the collapse load.",
      "The same specimen inputs run in a second solver, with both decks included. The collapse mode matches and peak loads agree within 5%.",
      "The report states the assumptions, the margins against a named design standard, the conclusions, and what the model can't tell you.",
    ],
    rewardUsd: 4_000,
  },
  {
    id: "original-problem-set",
    field: "Advanced math and physics",
    title: "20 original graduate-level problems that frontier models get wrong",
    description:
      "Write 20 original problems in advanced mathematics or theoretical physics, each with a full worked solution or proof and a way to check the answer. Ship the LaTeX source, the solutions and the verification.",
    criteria: [
      "20 problems at or above PhD qualifying exam level, spread across 4 or more areas.",
      "For each problem, dated drafts, the search queries you ran and the closest prior problems you found. Name the step each closest match leaves unsolved.",
      "Each problem specifies an exact answer with its equivalence rule, a numerical answer with a justified tolerance, or a precise claim to prove. Units and boundary conditions are given wherever they change the answer.",
      'Solutions justify every step. No "it can be shown", and no cited result without a precise reference.',
      "Numerical answers come with an independent computation whose error bound fixes the reported digits. Exact answers and proofs come with a machine-checked proof or an independent derivation signed by the reviewer.",
      "5 or more complete problem statements have proofs that build with pinned Lean 4 and mathlib. The reviewer matches each formal statement to the original, and #print axioms lists only propext, Classical.choice and Quot.sound.",
      "Model failures follow a protocol fixed up front: 3 named model snapshots, one prompt, the tools, the reasoning budget and a grading rubric. Each model fails each problem in at least 4 of its first 5 attempts. Include all 300 responses and run records.",
      "Each solution names the step that needs real mathematical justification and the first invalid step in a tempting wrong approach. The input and output of any symbolic computation are included.",
      "For each problem, an independent specialist signs a dated check of the statement, solution, difficulty and grading rubric. Include their qualifications, their corrections and a contact surrender.AI can confirm.",
    ],
    rewardUsd: 3_000,
  },
];
