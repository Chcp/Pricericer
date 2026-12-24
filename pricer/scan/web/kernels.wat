;; The inner loops of the recognisers, four numbers at a time (nets.js calls them). Compiled to kernels.wasm by
;; tools/scan/kernels.mjs. All addresses are in bytes, all counts in numbers.
(module
  (memory (export "memory") 1)

  ;; d[j] += v * s[j * step] for j < n, step 1 or 2
  (func (export "row") (param $d i32) (param $s i32) (param $v f32) (param $n i32) (param $step i32)
    (local $k v128) (local $fours i32) (local $rest i32)
    (local.set $k (f32x4.splat (local.get $v)))
    (local.set $fours (i32.shr_u (local.get $n) (i32.const 2)))
    (local.set $rest (i32.and (local.get $n) (i32.const 3)))
    (if (i32.eq (local.get $step) (i32.const 1))
      (then
        (if (local.get $fours) (then (loop $more
          (v128.store (local.get $d) (f32x4.add (v128.load (local.get $d)) (f32x4.mul (local.get $k) (v128.load (local.get $s)))))
          (local.set $d (i32.add (local.get $d) (i32.const 16)))
          (local.set $s (i32.add (local.get $s) (i32.const 16)))
          (br_if $more (local.tee $fours (i32.sub (local.get $fours) (i32.const 1))))))))
      (else
        (if (local.get $fours) (then (loop $more
          (v128.store (local.get $d) (f32x4.add (v128.load (local.get $d)) (f32x4.mul (local.get $k)
            (i8x16.shuffle 0 1 2 3 8 9 10 11 16 17 18 19 24 25 26 27 (v128.load (local.get $s)) (v128.load offset=16 (local.get $s))))))
          (local.set $d (i32.add (local.get $d) (i32.const 16)))
          (local.set $s (i32.add (local.get $s) (i32.const 32)))
          (br_if $more (local.tee $fours (i32.sub (local.get $fours) (i32.const 1))))))))) 
    (if (local.get $rest) (then (loop $one
      (f32.store (local.get $d) (f32.add (f32.load (local.get $d)) (f32.mul (local.get $v) (f32.load (local.get $s)))))
      (local.set $d (i32.add (local.get $d) (i32.const 4)))
      (local.set $s (i32.add (local.get $s) (i32.shl (local.get $step) (i32.const 2))))
      (br_if $one (local.tee $rest (i32.sub (local.get $rest) (i32.const 1))))))))

  ;; d[j] += w[0] * s[j] + w[1] * s[gap + j] + ... + w[7] * s[7 * gap + j] for j < n
  (func (export "mix") (param $d i32) (param $s i32) (param $gap i32) (param $w i32) (param $n i32)
    (local $k0 v128) (local $k1 v128) (local $k2 v128) (local $k3 v128) (local $k4 v128) (local $k5 v128) (local $k6 v128) (local $k7 v128)
    (local $s1 i32) (local $s2 i32) (local $s3 i32) (local $s4 i32) (local $s5 i32) (local $s6 i32) (local $s7 i32) (local $j i32) (local $end i32)
    (local.set $gap (i32.shl (local.get $gap) (i32.const 2)))
    (local.set $k0 (v128.load32_splat (local.get $w))) (local.set $k1 (v128.load32_splat offset=4 (local.get $w)))
    (local.set $k2 (v128.load32_splat offset=8 (local.get $w))) (local.set $k3 (v128.load32_splat offset=12 (local.get $w)))
    (local.set $k4 (v128.load32_splat offset=16 (local.get $w))) (local.set $k5 (v128.load32_splat offset=20 (local.get $w)))
    (local.set $k6 (v128.load32_splat offset=24 (local.get $w))) (local.set $k7 (v128.load32_splat offset=28 (local.get $w)))
    (local.set $s1 (i32.add (local.get $s) (local.get $gap))) (local.set $s2 (i32.add (local.get $s1) (local.get $gap)))
    (local.set $s3 (i32.add (local.get $s2) (local.get $gap))) (local.set $s4 (i32.add (local.get $s3) (local.get $gap)))
    (local.set $s5 (i32.add (local.get $s4) (local.get $gap))) (local.set $s6 (i32.add (local.get $s5) (local.get $gap)))
    (local.set $s7 (i32.add (local.get $s6) (local.get $gap)))
    (local.set $end (i32.shl (i32.and (local.get $n) (i32.const -4)) (i32.const 2)))
    (if (local.get $end) (then (loop $more
      (v128.store (i32.add (local.get $d) (local.get $j))
        (f32x4.add
          (f32x4.add
            (f32x4.add (f32x4.mul (local.get $k0) (v128.load (i32.add (local.get $s) (local.get $j)))) (f32x4.mul (local.get $k1) (v128.load (i32.add (local.get $s1) (local.get $j)))))
            (f32x4.add (f32x4.mul (local.get $k2) (v128.load (i32.add (local.get $s2) (local.get $j)))) (f32x4.mul (local.get $k3) (v128.load (i32.add (local.get $s3) (local.get $j))))))
          (f32x4.add
            (f32x4.add
              (f32x4.add (f32x4.mul (local.get $k4) (v128.load (i32.add (local.get $s4) (local.get $j)))) (f32x4.mul (local.get $k5) (v128.load (i32.add (local.get $s5) (local.get $j)))))
              (f32x4.add (f32x4.mul (local.get $k6) (v128.load (i32.add (local.get $s6) (local.get $j)))) (f32x4.mul (local.get $k7) (v128.load (i32.add (local.get $s7) (local.get $j))))))
            (v128.load (i32.add (local.get $d) (local.get $j))))))
      (br_if $more (i32.lt_u (local.tee $j (i32.add (local.get $j) (i32.const 16))) (local.get $end))))))
    (local.set $end (i32.shl (local.get $n) (i32.const 2)))
    (if (i32.lt_u (local.get $j) (local.get $end)) (then (loop $one
      (f32.store (i32.add (local.get $d) (local.get $j))
        (f32.add (f32.load (i32.add (local.get $d) (local.get $j)))
          (f32.add
            (f32.add
              (f32.add (f32.mul (f32.load (local.get $w)) (f32.load (i32.add (local.get $s) (local.get $j)))) (f32.mul (f32.load offset=4 (local.get $w)) (f32.load (i32.add (local.get $s1) (local.get $j)))))
              (f32.add (f32.mul (f32.load offset=8 (local.get $w)) (f32.load (i32.add (local.get $s2) (local.get $j)))) (f32.mul (f32.load offset=12 (local.get $w)) (f32.load (i32.add (local.get $s3) (local.get $j))))))
            (f32.add
              (f32.add (f32.mul (f32.load offset=16 (local.get $w)) (f32.load (i32.add (local.get $s4) (local.get $j)))) (f32.mul (f32.load offset=20 (local.get $w)) (f32.load (i32.add (local.get $s5) (local.get $j)))))
              (f32.add (f32.mul (f32.load offset=24 (local.get $w)) (f32.load (i32.add (local.get $s6) (local.get $j)))) (f32.mul (f32.load offset=28 (local.get $w)) (f32.load (i32.add (local.get $s7) (local.get $j)))))))))
      (br_if $one (i32.lt_u (local.tee $j (i32.add (local.get $j) (i32.const 4))) (local.get $end)))))))

  ;; d[j] = max(d[j], 0) for j < n, and up to three numbers after that
  (func (export "relu") (param $d i32) (param $n i32)
    (local $end i32)
    (local.set $end (i32.add (local.get $d) (i32.shl (local.get $n) (i32.const 2))))
    (loop $more
      (v128.store (local.get $d) (f32x4.max (v128.load (local.get $d)) (v128.const f32x4 0 0 0 0)))
      (br_if $more (i32.lt_u (local.tee $d (i32.add (local.get $d) (i32.const 16))) (local.get $end)))))

  ;; d[j] += s[j] for j < n, and up to three numbers after that
  (func (export "add") (param $d i32) (param $s i32) (param $n i32)
    (local $end i32)
    (local.set $end (i32.add (local.get $d) (i32.shl (local.get $n) (i32.const 2))))
    (loop $more
      (v128.store (local.get $d) (f32x4.add (v128.load (local.get $d)) (v128.load (local.get $s))))
      (local.set $s (i32.add (local.get $s) (i32.const 16)))
      (br_if $more (i32.lt_u (local.tee $d (i32.add (local.get $d) (i32.const 16))) (local.get $end)))))

  ;; out[r] = the 64 whole numbers at q (2 bytes each) times row r of g (64 bytes a row), for r < rows
  (func (export "dots") (param $out i32) (param $q i32) (param $g i32) (param $rows i32)
    (local $q0 v128) (local $q1 v128) (local $q2 v128) (local $q3 v128) (local $q4 v128) (local $q5 v128) (local $q6 v128) (local $q7 v128)
    (local $a v128) (local $b v128) (local $c v128) (local $e v128) (local $sum v128)
    (local.set $q0 (v128.load (local.get $q))) (local.set $q1 (v128.load offset=16 (local.get $q)))
    (local.set $q2 (v128.load offset=32 (local.get $q))) (local.set $q3 (v128.load offset=48 (local.get $q)))
    (local.set $q4 (v128.load offset=64 (local.get $q))) (local.set $q5 (v128.load offset=80 (local.get $q)))
    (local.set $q6 (v128.load offset=96 (local.get $q))) (local.set $q7 (v128.load offset=112 (local.get $q)))
    (loop $row
      (local.set $a (v128.load (local.get $g))) (local.set $b (v128.load offset=16 (local.get $g)))
      (local.set $c (v128.load offset=32 (local.get $g))) (local.set $e (v128.load offset=48 (local.get $g)))
      (local.set $sum (i32x4.add
        (i32x4.add
          (i32x4.add (i32x4.dot_i16x8_s (i16x8.extend_low_i8x16_s (local.get $a)) (local.get $q0)) (i32x4.dot_i16x8_s (i16x8.extend_high_i8x16_s (local.get $a)) (local.get $q1)))
          (i32x4.add (i32x4.dot_i16x8_s (i16x8.extend_low_i8x16_s (local.get $b)) (local.get $q2)) (i32x4.dot_i16x8_s (i16x8.extend_high_i8x16_s (local.get $b)) (local.get $q3))))
        (i32x4.add
          (i32x4.add (i32x4.dot_i16x8_s (i16x8.extend_low_i8x16_s (local.get $c)) (local.get $q4)) (i32x4.dot_i16x8_s (i16x8.extend_high_i8x16_s (local.get $c)) (local.get $q5)))
          (i32x4.add (i32x4.dot_i16x8_s (i16x8.extend_low_i8x16_s (local.get $e)) (local.get $q6)) (i32x4.dot_i16x8_s (i16x8.extend_high_i8x16_s (local.get $e)) (local.get $q7))))))
      (i32.store (local.get $out) (i32.add
        (i32.add (i32x4.extract_lane 0 (local.get $sum)) (i32x4.extract_lane 1 (local.get $sum)))
        (i32.add (i32x4.extract_lane 2 (local.get $sum)) (i32x4.extract_lane 3 (local.get $sum)))))
      (local.set $out (i32.add (local.get $out) (i32.const 4)))
      (local.set $g (i32.add (local.get $g) (i32.const 64)))
      (br_if $row (local.tee $rows (i32.sub (local.get $rows) (i32.const 1)))))))
