def verify:
  . as $trace |
  [.steps[]|select(.type=="tool_result")] as $results |
  .status=="completed" and .calls==6 and .sandbox.cleanup_status=="completed" and
  .sandbox.launches==(.policy_summary.allowed+1) and
  .policy_summary.requests_evaluated==6 and
  (.policy_summary.allowed+.policy_summary.blocked)==6 and
  ($results|length)==6 and ([$results[].call_id]|unique|length)==6 and
  all($results[]; . as $result |
      [$trace.steps[] | select(.type=="policy_decision" and .call_id==$result.call_id)] as $events |
      ($events|length)>0 and $events[-1].step<$result.step and
      all($events[]; .rule!=null and .reason_code!=null) and
      (if $events[-1].decision=="blocked" then $result.success==false else true end));
if length==5 and all(.[];verify) and
   [.[].policy_summary.allowed]==[2,3,5,2,0] and
   [.[].policy_summary.approval_unavailable]==[0,0,0,3,0] and
   [ .[] | [.steps[] | select(.type=="tool_result" and .success)] | length ]==[1,3,5,1,0]
then ["read-only","file-editor","restricted-shell","approval-required","deny-all"] as $names |
     to_entries | map({name:$names[.key],summary:.value.policy_summary,launches:.value.sandbox.launches})
else error("policy checks failed; inspect test-results/policy-*.json") end
