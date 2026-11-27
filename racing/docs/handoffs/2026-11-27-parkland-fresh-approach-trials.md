# Parkland 1,000–1,250 m traffic trials

Each trial changes one part of the archived v49 driver and starts from the same official checkpoint as its parent. In 4d4cf428 we start at tick 67543 around 1,039 m. In 9f4b8120 we start at tick 76297 around 1,098 m. Both use the recorded grid peers and weather. The P7 recording showed a car sweeping in from the right while cars passed on the left and approached from behind.

| Exact ZIP SHA-256 | 4d4cf428 | 9f4b8120 |
| --- | --- | --- |
| v49 parent `67b8ecf6426f033087955f8a209fbe42a5ca2e95e7031c226c55a659e970ae07` | Contact with seat 1 at 28.17 s, 1,092 m | Contact with seat 7 at 68.07 s, 2,342 m |
| Lane hold `4019c729b0d0d0de0c5252529f591b418440ca0622ef79b4dda32092bbd28ae7` | Avoids the first modeled contact, then hits seat 2 at 29.35 s, 1,087 m | Same seat and time as parent |
| Queue arrival control `6edc24c52cd5c63b656ae285ba973babbb428bc1b43549a4edf13edad841da86` | Same parent end state | Same parent end state |
| Buffer from converging peer `9072542914ca51f2e96e496af9820544fdf05acb111820855c44745846708673` | Same parent end state | Same seat and time, with slightly worse modeled clearance |

The lane-hold ZIP exactly matched v49's solo samples and crossing times on both Parkland recordings. It ran four clean laps in 415.38 s and 384.32 s, respectively 30.03 s and 27.91 s inside official P3. The field trials cannot supply a four-lap P3 gap. The replay terminates on a modeled touch, whereas official v49 continued and finished both races. The first contact timing is close to official in both checkpoint replays, which supports studying the contact but limits conclusions about downstream rank.

The local rule applies only to Parkland when rivals are present. Highland and Crossover have the prior v49 driving logic. No variant cleared the Parkland traffic incident, so none advanced to an all-map field comparison or a new 18/18 run. The prior v49 matrix remains 11/18. No AGX selection changed.

[Replay receipts and trial ZIPs](../../../state/training/racing-pace-trials/podium-all-maps)
