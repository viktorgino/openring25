<!-- SPDX-License-Identifier: MIT -->
# OpenRing25 Bring-Up of Boards and Rings

**Document ID:** `OR25-SPEC-BRU-001`  
**Revision:** `1.0.0`  

This document defines the program `or25_bringup` in `sw/tools`, which tests real boards and rings and writes a report. [hw/TEST_PLAN.md](../hw/TEST_PLAN.md) says when to run it with which boards.

Everything here is `ORIGINAL` unless marked otherwise. Status labels are defined in [SOURCES.md](SOURCES.md).

## 1. What Is Tested

One run tests a ring with up to one TimingMaster and any number of slaves and listeners. Each of them is a board on an SPI port of this computer. Other nodes of the same ring can be on another computer with a run of its own.

**Source:** `ORIGINAL`

| Test | Boards of the run | What it shows |
| :--- | :--- | :--- |
| Board check | Any, with `--check` | SPI port, gateware and clock work. Sends no light. |
| Loop | A master whose light goes back to its own receiver | The optical path and the receiver, without a second clock |
| Ring | A master and at least one slave | Clock recovery and forwarding as well |
| Tap | A listener | The receiver on a ring of other devices. Sends no light. |

Not tested: control messages, because the gateware does not send any (`host_driver.md` section 1). The program cannot judge the eye diagram or the sound of the audio either. A person has to do that.

## 2. What the Ring Carries

- The master sends the test pattern of `gateware.md` section 8.2, with boundary descriptor 15. So all 60 payload bytes are streaming bytes.
- With `--audio`, the master sends its I2S input in bytes 1 to 8 and the first slave of the run its own in bytes 9 to 16, 4 bytes for each channel. Slaves play bytes 1 to 8. The master plays bytes 9 to 16, or bytes 1 to 8 if the run has no slave: that is its own sound after a trip round the ring.
- Bytes 61 and 62 are 0.

## 3. What Counts as an Error

A change of a single UI always breaks a rule of the line code, because it adds or removes the edge at the start of a bit. So the counters of the gateware see nearly all errors, in all frames.

**Source:** `ORIGINAL`

| Error | Where it comes from | Seen in |
| :--- | :--- | :--- |
| Frame with a line code error | `FRAME_ERRORS.low` | All frames |
| Frame with a parity error only | `FRAME_ERRORS.high` | All frames |
| Loss of frame lock or block lock | `LOCK_COUNT` | All frames |
| Loss of the PLL lock, clock chip did not answer | Events `pll_lost`, `clock_fault` | At any time |
| Interruption | The node was not ready (section 4) in a poll, and was ready in the one before | At any time |
| Unknown preamble | Frame records | Samples |
| Wrong content | Frame records: a bit in the payload that does not fit the 15 bits before it, or 15 zeros in a row, in a frame with right line code and parity. Not for a listener in a run without a master. | Samples |

- **Samples.** The SPI port cannot carry all frames. The program records for about 1 ms, 10 times per second, which is about 1 % of the frames.
- **Preambles** are the only UIs that no counter checks: 8 of 1024. So a frame counts as 504 bits, not 512.
- **Where an error arose.** A slave that receives a damaged frame sends it on with a wrong parity bit (`phy_layer.md` section 6.2). So a line code error arose on the link into the node that reports it. A parity error alone usually arose earlier in the ring, and the master sees the errors of the whole ring.

## 4. Steps

**Source:** `ORIGINAL`

| Step | Actions | Ends |
| :--- | :--- | :--- |
| 1. Port | For each board: read `ID` and `VERSION`, then write each of the 256 values to `SCRATCH` and read it back together with `ID` | At the first wrong value the run has failed |
| 2. Start | Start all nodes, the master last | |
| 3. Close | Wait until all slaves are forwarding and the lock of the master is stable. Then the master closes the ring. | When all nodes are ready. After the waiting time (10 s, option `--wait`) the run has failed, and the report says what each node was waiting for. |
| 4. Settle | Turn on the audio, then wait 100 ms | |
| 5. Measure | Poll all nodes every millisecond and add up the errors | After the measuring time, or with Ctrl+C |
| 6. Stop | Stop all nodes, which turns off the light. Write the report. | |

- **Ready** means the state `ring_closed`, and for a slave also `forwarding` and `settled` in `CORE_STATUS`.
- With `--check`, a node is ready once its clock runs, and steps 3 to 5 are left out.
- During the measurement nothing is restarted. A ring that comes back by itself goes on being measured.
- An error of the driver (`host_driver.md` section 4) ends the run, and it has failed.

## 5. Result

The number of bits is that of the frames in the control blocks which the node has counted: 16 frames with 504 bits for each block. So a ring that stands still gives no bits.

With $k$ damaged frames in $n$ bits, the bit error rate is below $\lambda / n$ with a confidence of 95 %. $\lambda$ is the upper limit of a Poisson distribution, by the approximation of Wilson and Hilferty with $m = k + 1$:

$$\lambda = m \left(1 - \frac{1}{9m} + \frac{1.645}{3\sqrt{m}}\right)^3$$

For $k = 0$ this gives 2.97, and the exact value is 3.00. The formula assumes that errors come one by one. Errors in bursts make it too small.

**Source:** `ORIGINAL`

| Result | Condition | Exit code |
| :--- | :--- | :---: |
| `passed` | No error of section 3 at any node, and at each node the limit for the bit error rate is below $10^{-9}$ (`phy_layer.md` section 2.2). That takes about 2 min 15 s at 44.1 kHz. With `--check`: step 1 and the clock are right. | 0 |
| `too short` | No error, but not enough bits | 1 |
| `failed` | Anything else | 1 |

A wrong command line gives the exit code 2.

One error in a run of many hours can still fit the bit error rate target, but the result is `failed`. The report shows the rate, so a person can decide.

## 6. The Report

A Markdown text, on the standard output and with `--report` also in a file. It has the result with the reasons, the settings of the run, the counts of each node, and a list of events with their time since the start. The list has the first 200 events. After that they are only counted.

It holds no payload data and no names or addresses of nodes, so a report from a real ring contains no personal data.

## 7. Permit to Send

A run with a master or a slave needs the option `--only-openring25`. With it the user confirms what `host_driver.md` section 5 asks for: every node on the ring is an OpenRing25 node.
