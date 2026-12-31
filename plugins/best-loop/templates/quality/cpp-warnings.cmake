# best-loop の C++ 警告案。ループが書く対象（候補実装など）だけに付ける。
#   include(cpp-warnings.cmake)
#   best_loop_strict_warnings(champ_candidate)
# 元のコード（参照実装など）には付けない。-Werror があると古い警告でもビルドが落ちるため。
function(best_loop_strict_warnings target)
  target_compile_options(${target} PRIVATE
    -Wall -Wextra -Wpedantic
    -Wshadow -Wconversion -Wsign-conversion -Wdouble-promotion
    -Wold-style-cast -Wnull-dereference
    -Werror)
endfunction()
