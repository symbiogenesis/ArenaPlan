| Trace | Planner | Pool bytes | Saved | Gap | ms | RSS KiB | Child KiB |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| pipeline | ArenaPlan | scratch=7 | 2 | 0 | 11.779 | 27164 | — |
| pipeline | MiniMalloc | scratch=7 | 2 | 0 | 3.197 | 30216 | — |
| pipeline | ExecuTorch | scratch=7 | 2 | 0 | 0.669 | 487004 | 178492 |
| pipeline | TFLite Micro | scratch=7 | 2 | 0 | 8.656 | 26752 | 26624 |
| pipeline | idealloc 1 | scratch=7 | 2 | 0 | 24.636 | 27892 | 26052 |
| pipeline | idealloc 2 | scratch=7 | 2 | 0 | 8.452 | 27700 | 25816 |
| pipeline | idealloc 3 | scratch=7 | 2 | 0 | 8.743 | 27452 | 25568 |
| audio | ArenaPlan | scratch=960 | 800 | 0 | 13.419 | 27316 | — |
| audio | MiniMalloc | scratch=960 | 800 | 0 | 1.571 | 30460 | — |
| audio | ExecuTorch | scratch=960 | 800 | 0 | 1.118 | 486992 | 178400 |
| audio | TFLite Micro | scratch=960 | 800 | 0 | 9.846 | 26796 | 26796 |
| audio | idealloc 1 | scratch=960 | 800 | 0 | 9.227 | 27336 | 25448 |
| audio | idealloc 2 | scratch=960 | 800 | 0 | 7.270 | 26872 | 26872 |
| audio | idealloc 3 | scratch=960 | 800 | 0 | 7.758 | 26756 | 26756 |
| residual | ArenaPlan | 1=384 | 0 | 0 | 11.059 | 27972 | — |
| residual | MiniMalloc | 1=384 | 0 | 0 | 3.219 | 29380 | — |
| residual | ExecuTorch | 1=384 | 0 | 0 | 0.778 | 487216 | 178744 |
| residual | TFLite Micro | 1=384 | 0 | 0 | 10.815 | 26792 | 26792 |
| residual | idealloc | unsupported | — | — | — | — | — |
| hello_world_float | ArenaPlan | arena=128 | 0 | 0 | 10.590 | 27612 | — |
| hello_world_float | MiniMalloc | arena=128 | 0 | 0 | 2.417 | 29040 | — |
| hello_world_float | ExecuTorch | arena=128 | 0 | 0 | 0.733 | 487080 | 178876 |
| hello_world_float | TFLite Micro | arena=128 | 0 | 0 | 9.783 | 26400 | 26144 |
| hello_world_float | idealloc | unsupported | — | — | — | — | — |
| hello_world_int8 | ArenaPlan | arena=32 | 0 | 0 | 9.822 | 28608 | — |
| hello_world_int8 | MiniMalloc | arena=32 | 0 | 0 | 2.473 | 30616 | — |
| hello_world_int8 | ExecuTorch | arena=32 | 0 | 0 | 0.717 | 487364 | 178868 |
| hello_world_int8 | TFLite Micro | arena=32 | 0 | 0 | 5.093 | 26400 | 25312 |
| hello_world_int8 | idealloc | unsupported | — | — | — | — | — |
| micro_speech_quantized | ArenaPlan | arena=5968 | 0 | 0 | 11.362 | 27976 | — |
| micro_speech_quantized | MiniMalloc | arena=5968 | 0 | 0 | 1.517 | 30480 | — |
| micro_speech_quantized | ExecuTorch | arena=5968 | 0 | 0 | 1.413 | 487172 | 178728 |
| micro_speech_quantized | TFLite Micro | arena=5968 | 0 | 0 | 8.846 | 26400 | 25300 |
| micro_speech_quantized | idealloc | unsupported | — | — | — | — | — |
| person_detect | ArenaPlan | arena=55296 | 0 | 0 | 19.835 | 27324 | — |
| person_detect | MiniMalloc | arena=55296 | 0 | 0 | 3.659 | 30732 | — |
| person_detect | ExecuTorch | rejected | — | — | — | — | — |
| person_detect | TFLite Micro | arena=55296 | 0 | 0 | 10.046 | 27600 | 27472 |
| person_detect | idealloc | unsupported | — | — | — | — | — |
