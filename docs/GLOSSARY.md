# Glossary

Every acronym in this project, defined once.

| Term | Means |
|---|---|
| **Mode S** | The radio protocol. "Select." The air traffic surveillance system where every aircraft has a unique address, so a ground radar can talk to one specific plane instead of shouting at all of them. |
| **ADS-B** | Automatic Dependent Surveillance, Broadcast. Planes announcing their own GPS position, unprompted, about once a second. Rides on top of Mode S. The **B** is why this project is legal: it is a broadcast, meant for anyone. |
| **squitter** | A broadcast nobody asked for. The plane just talks. An *extended* squitter is the long 112-bit version that carries real content. |
| **DF** | Downlink Format. The top 5 bits of every message. Says what kind of message it is. **17** is ADS-B and is the one we care about. |
| **ICAO address** | A permanent 24-bit serial number burned into the aircraft's transponder. Like a MAC address for a plane. Written as 6 hex digits, e.g. `4008F9`. ICAO is the International Civil Aviation Organization, the UN body that hands out the number blocks. |
| **ME** | Message, Extended squitter. The 56-bit payload sitting in the middle of a DF17. The actual content. |
| **TC** | Type Code. The top 5 bits of the ME. Says what the payload contains. 4 = flight number, 11 = position, 19 = speed. |
| **CRC** | Cyclic Redundancy Check. A checksum. Catches messages that got scrambled by the radio. |
| **LFSR** | Linear Feedback Shift Register. The physical circuit a CRC actually is: a row of flip-flops with XOR gates wired between them. See `air_traffic_radar/crc.py`. |
| **syndrome** | The result of running the checksum over a whole message including its own checksum bytes. Zero means clean. Nonzero tells you *which* bits are wrong, not just that something is. |
| **CPR** | Compact Position Reporting. The scheme where a plane sends its position in two halves that must be combined. The hard part of the project. Phase 2. |
| **Avro** | A binary file format. Only relevant because it is how OpenSky packaged the sample. `tools/flatten_avro.py` converts it away and nothing else ever sees it. |
| **feed handler** | Industry term for software that consumes a fast stream of small messages, some of them broken, and maintains an accurate live picture. Exchange market data systems are feed handlers. So is this. |

## Message anatomy, for reference

A 112-bit (14 byte) extended squitter:

```
8d      4008f9     5855a1fce9b573      f44570
|       |          |                   |
|       |          |                   +-- 3 bytes: parity (the checksum)
|       |          +-- 7 bytes: ME payload (the content)
|       +-- 3 bytes: ICAO address (who sent it)
+-- 1 byte: top 5 bits are the DF (what kind of message)

byte 0  bytes 1-3  bytes 4-10          bytes 11-13
```

The ME payload has its own type field in *its* top 5 bits, which is the TC.
So `raw[0] >> 3` gives the DF and `raw[4] >> 3` gives the TC. Same trick,
one layer down.
