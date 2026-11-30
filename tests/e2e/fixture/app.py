import anthropic

client = anthropic.Anthropic()
r = client.messages.create(model="claude-sonnet-5-5", max_tokens=5, messages=[])
