W=/private/tmp/claude-501/s/798345119775/scratchpad/work/core-pipeline
n=$1; shift; tag=${TAG:-$n}
perl -e 'alarm 240; exec @ARGV' $W/engine --in $W/mesh/$n.rpm --out $W/out_$tag.rpm "$@" > $W/log_$tag.txt 2> $W/err_$tag.txt; rc=$?
echo "== $tag [$*] exit=$rc"; grep -E 'result|error|warning|projection' $W/log_$tag.txt; grep -iE "fail|skip|repeated|Invalid" $W/err_$tag.txt | sort | uniq -c | sort -rn | head -3
