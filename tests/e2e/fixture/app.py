import anthropic

client = anthropic.Anthropic()
r = client.messages.create(model="claude-sonnet-4-5", max_tokens=5, temperature=0.2, messages=[])
