permit (
  principal is AgentCore::IamEntity,
  action == AgentCore::Action::"proposal___submit_proposal",
  resource == AgentCore::Gateway::"arn:aws:bedrock-agentcore:eu-north-1:111122223333:gateway/rl-tools-live-klmnopqrst"
)
when {
  (
    principal.id == "arn:aws:sts::111122223333:assumed-role/rl-agent"
    || principal.id like "arn:aws:sts::111122223333:assumed-role/rl-agent/*"
  )
  && context.input has action_class
  && ["runbook_step", "propose_pr"].contains(context.input.action_class)
};
