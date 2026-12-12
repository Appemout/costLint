"""CL001 rebuild (2026-12-12): agent loops with no turn limit, real limits recognised, strict
LLM-call detection, rate-limit-only retries. Patterns from 923 GitHub files with loops around LLM
calls; each case below mirrors a judged real loop (benchmark/labels.jsonl)."""
from costlint.scanner import scan_source


def rules(code: str) -> list[str]:
    return [f.rule_id for f in scan_source(code) if f.rule_id == "CL001"]


# ------------------------------------------------------------------ agent loops (new)

def test_anthropic_tool_use_loop_without_limit_is_flagged():
    code = '''
def run(request):
    messages = [{"role": "user", "content": request}]
    while True:
        resp = client.messages.create(model="m", max_tokens=1024, tools=tools, messages=messages)
        if resp.stop_reason != "tool_use":
            break
        messages.append({"role": "assistant", "content": resp.content})
        messages.append({"role": "user", "content": run_tools(resp)})
'''
    assert rules(code) == ["CL001"]
    finding = [f for f in scan_source(code) if f.rule_id == "CL001"][0]
    assert finding.facts["Exit"] == "only when the model stops asking for more (its own decision)"


def test_while_stop_reason_condition_without_limit_is_flagged():
    code = '''
def run(messages):
    response = client.messages.create(model="m", max_tokens=10, messages=messages)
    while response.stop_reason == "tool_use":
        messages.append({"role": "user", "content": run_tools(response)})
        response = client.messages.create(model="m", max_tokens=10, messages=messages)
    return response
'''
    assert rules(code) == ["CL001"]


def test_openai_while_not_done_agent_loop_is_flagged():
    code = '''
def chat(messages):
    done = False
    while not done:
        r = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        if r.choices[0].finish_reason == "tool_calls":
            messages.append(r.choices[0].message)
            messages.extend(call_tools(r))
        else:
            done = True
'''
    assert rules(code) == ["CL001"]


def test_continue_then_break_agent_loop_is_flagged():  # mcp-client-sample
    code = '''
def run(messages):
    while True:
        completion = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        if completion.choices[0].message.tool_calls:
            messages.append(completion.choices[0].message)
            continue
        break
'''
    assert rules(code) == ["CL001"]


def test_responses_api_loop_fed_by_tuple_assignment_is_flagged():  # balancer
    code = '''
def run(response):
    while True:
        outputs, calls = handle_tool_calls(response)
        if not outputs:
            return response.output_text
        response = client.responses.create(model="m", input=outputs, previous_response_id=response.id)
'''
    assert rules(code) == ["CL001"]


def test_langchain_llm_invoke_agent_loop_is_flagged():
    code = '''
from langchain_openai import ChatOpenAI
llm = ChatOpenAI(model="gpt-4o", max_tokens=100)
def run(messages):
    while True:
        reply = llm.invoke(messages)
        if not reply.tool_calls:
            return reply
        messages.append(reply)
'''
    assert rules(code) == ["CL001"]


def test_agent_loop_in_helper_behind_paced_chat_loop_is_flagged_once():
    code = '''
def ask(messages):
    while True:
        resp = client.messages.create(model="m", max_tokens=10, messages=messages)
        if resp.stop_reason != "tool_use":
            return resp
        messages.append({"role": "user", "content": run_tools(resp)})

def main():
    while True:
        q = input("> ")
        print(ask([{"role": "user", "content": q}]))
'''
    findings = [f for f in scan_source(code) if f.rule_id == "CL001"]
    assert [f.line_number for f in findings] == [3]  # the inner agent loop, not the chat loop


# ------------------------------------------------------------------ limits that bound the loop

def test_limits_bound_the_agent_loop():
    for guard in (
        "if turns == MAX_TOOL_ROUNDS:\n            raise RuntimeError('too many rounds')",
        "if turns >= limits['maxSteps']:\n            break",
        "if time.time() > deadline:\n            break",
    ):
        code = f'''
def run(messages):
    turns = 0
    while True:
        {guard}
        resp = client.messages.create(model="m", max_tokens=10, messages=messages)
        if resp.stop_reason != "tool_use":
            return resp
        messages.append({{"role": "user", "content": run_tools(resp)}})
        turns += 1
'''
        assert rules(code) == [], guard


def test_countdown_retry_is_bounded():  # VisBrowse-Bench
    code = '''
def ask(prompt):
    tries = 10
    while True:
        if tries < 0:
            return "time_out"
        try:
            return client.chat.completions.create(model="m", messages=[prompt], max_tokens=10)
        except Exception:
            tries -= 1
            continue
'''
    assert rules(code) == []


def test_counter_compared_without_leaving_the_loop_is_not_a_limit():  # Adversarial-Reasoning
    code = '''
def ask(prompt):
    attempts = 0
    while True:
        try:
            return client.chat.completions.create(model="m", messages=[prompt], max_tokens=10)
        except Exception:
            if attempts + 1 == max_tries:
                log("last try")
            attempts += 1
            continue
'''
    assert rules(code) == ["CL001"]


def test_counter_that_is_only_printed_is_not_a_limit():  # webagents demo
    code = '''
def run(messages):
    step = 0
    while True:
        step += 1
        print(f"step {step}")
        r = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        if not r.choices[0].message.tool_calls:
            break
        messages.append(r.choices[0].message)
'''
    assert rules(code) == ["CL001"]


def test_loop_that_always_ends_after_one_pass_is_not_flagged():
    code = '''
def ask(messages):
    while True:
        r = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        messages.append(r.choices[0].message)
        break
'''
    assert rules(code) == []


# ------------------------------------------------------------------ pacing

def test_chat_interface_input_paces_the_loop():  # llm-zoomcamp workshops
    code = '''
def run(messages):
    while True:
        question = chat_interface.input()
        messages.append({"role": "user", "content": question})
        r = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
'''
    assert rules(code) == []


def test_scheduler_sleeping_between_items_is_paced():  # Facebook auto-posting scheduler
    code = '''
def main():
    while True:
        for t in SCHEDULE:
            wait_until(t)
            caption = client.models.generate_content(model="gemini-2.5-flash", contents="caption")
            post(caption)
            time.sleep(60)
'''
    assert rules(code.replace("def main", "from google import genai\ndef main")) == []


# ------------------------------------------------------------------ LLM calls

def test_openai_agents_runner_in_endless_loop_is_flagged():
    code = '''
while True:
    result = Runner.run_sync(agent, history)
    history = result.to_input_list()
'''
    assert rules(code) == ["CL001"]


def test_name_only_calls_are_not_llm_calls():
    for call in ("agent.run(task)", "self.router.generate(task)", "client.send(task)", "get_llm_router()"):
        code = f"while True:\n    {call}\n"
        assert rules(code) == [], call


# ------------------------------------------------------------------ blind round (670 new files)

def test_handler_that_leaves_only_for_one_error_still_retries_the_rest():
    code = '''
def chat(**kwargs):
    while True:
        try:
            return client.chat.completions.create(**kwargs)
        except Exception as e:
            if "maximum context length" in str(e):
                return "ERROR::reduce_length"
            time.sleep(0.1)
'''
    assert rules(code) == ["CL001"]


def test_sleep_before_a_retry_is_backoff_not_a_schedule():
    code = '''
def ask(prompt):
    while True:
        time.sleep(1)
        try:
            return client.completions.create(model="m", prompt=prompt, max_tokens=10)
        except Exception:
            time.sleep(10)
'''
    assert rules(code) == ["CL001"]


def test_retry_until_reply_passes_a_check_is_flagged():
    code = '''
def query(messages, check):
    while True:
        completion = client.chat.completions.create(model="m", messages=messages, max_tokens=800)
        text = completion.choices[0].message.content
        valid = check(text)
        if not valid:
            continue
        return text
'''
    assert rules(code) == ["CL001"]


def test_reply_retry_that_drops_a_parameter_each_time_is_bounded():
    code = '''
def complete(model, messages, params):
    while True:
        response = client.chat.completions.create(model=model, messages=messages, **params)
        content = response.choices[0].message.content
        if not content and "max_completion_tokens" in params:
            del params["max_completion_tokens"]
            continue
        return content
'''
    assert rules(code) == []


def test_agent_loop_through_local_function_reading_global_history_is_flagged():
    code = '''
history = []
def single_chat_completion():
    return client.chat.completions.create(model="m", messages=history, tools=tools, max_tokens=10)

def respond(text):
    history.append({"role": "user", "content": text})
    completion = single_chat_completion()
    while completion.choices[0].message.tool_calls:
        for call in completion.choices[0].message.tool_calls:
            history.append({"role": "tool", "tool_call_id": call.id, "content": run(call)})
        completion = single_chat_completion()
    return completion
'''
    assert rules(code) == ["CL001"]


def test_worker_reading_a_queue_is_paced():
    code = '''
import queue
def worker():
    audio_q = queue.Queue()
    while True:
        chunk = audio_q.get(timeout=3)
        text = client.chat.completions.create(model="m", messages=[chunk], max_tokens=10)
        print(text)
'''
    assert rules(code) == []


def test_human_approval_paces_the_loop():
    code = '''
def call(messages, approval_callback):
    while True:
        resp = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        if not resp.choices[0].message.tool_calls:
            return resp
        messages = messages + [resp.choices[0].message]
        decisions = prompt_for_approval_decisions(resp, approval_callback)
        messages.append(decisions)
'''
    assert rules(code) == []


def test_limit_checked_through_a_flag_variable_is_a_limit():
    code = '''
def run(messages):
    tool_round = 0
    while True:
        allow_tools = tool_round < MAX_ROUNDS
        resp = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        calls = resp.choices[0].message.tool_calls
        if not allow_tools or not calls:
            return resp
        tool_round += 1
        messages.append(run_tools(calls))
'''
    assert rules(code) == []


def test_doubling_budget_up_to_a_cap_is_a_limit():
    code = '''
def complete(messages, budget):
    while True:
        r = client.chat.completions.create(model="m", messages=messages, max_tokens=budget)
        if r.choices[0].finish_reason != "length":
            return r
        messages.append(r.choices[0].message)
        if budget >= CAP:
            raise RuntimeError("truncated")
        budget *= 2
'''
    assert rules(code) == []


def test_retry_that_shrinks_its_input_is_bounded():
    code = '''
async def consolidate(items):
    while len(items) > 1:
        try:
            text = ""
            for item in items:
                text += item
            return await client.chat.completions.create(model="m", messages=[text], max_tokens=10)
        except TokenLimitError:
            items.remove(lowest(items))
'''
    assert rules(code) == []


def test_try_else_break_with_reraise_runs_once():
    code = '''
def predict(messages):
    while True:
        try:
            response = client.chat.completions.create(model="m", messages=messages, max_tokens=10)
            messages = messages + [response]
        except Exception as e:
            raise e
        else:
            break
    return response
'''
    assert rules(code) == []


def test_helper_that_runs_out_of_fallbacks_stops_the_loop():
    code = '''
def invoke(messages):
    mode = "high"
    while True:
        try:
            return client.chat.completions.create(model="m", messages=messages, max_tokens=10, mode=mode)
        except Exception as e:
            nxt = next_mode(mode)
            if nxt is None:
                raise
            mode = nxt
'''
    assert rules(code) == []


def test_running_down_budget_in_loop_condition_is_a_limit():
    code = '''
class Agent:
    def run(self):
        while self.remaining:
            resp = client.responses.create(model="m", input=self.context, max_output_tokens=10)
            self.context.append(resp.output)
'''
    assert rules(code) == []


def test_unbilled_errors_retry_is_not_flagged():
    for err in ("NotFoundError", "ContextWindowExceededError"):
        code = f'''
def ask(messages):
    while True:
        try:
            return client.chat.completions.create(model="m", messages=messages, max_tokens=10)
        except {err}:
            messages = messages[1:]
'''
        assert rules(code) == [], err


# ------------------------------------------------------------------ frozen test repos (172)

def test_input_passed_to_an_executor_waits_for_the_user():
    code = '''
async def chat(agent):
    loop = asyncio.get_event_loop()
    while True:
        user_message = await loop.run_in_executor(None, input)
        result = await Runner.run(agent, user_message)
        history.append(result)
'''
    assert rules(code) == []


def test_method_in_file_that_calls_input_paces_the_loop():
    code = '''
class ConsoleBroker:
    def ask(self, prompt=None):
        return (self.reader or input)(prompt)

CONSOLE = ConsoleBroker()

def main():
    history = []
    while True:
        query = CONSOLE.ask()
        history.append({"role": "user", "content": query})
        resp = client.messages.create(model="m", max_tokens=10, messages=history)
        history.append({"role": "assistant", "content": resp.content})
'''
    assert rules(code) == []


def test_approval_helper_from_another_file_paces_the_loop():
    for helper in ("input_with_fallback", "confirm_with_fallback", "prompt_yes_no", "ask_question"):
        code = f'''
def main(agent, inputs):
    while True:
        result = Runner.run_sync(agent, inputs)
        inputs = result.to_input_list()
        answer = {helper}("Continue? ")
        inputs.append(answer)
'''
        assert rules(code) == [], helper


def test_agents_sdk_interruptions_loop_waits_for_approval():
    code = '''
async def main(agent, state):
    result = await Runner.run(agent, "hi")
    while result.interruptions:
        state = result.to_state()
        for item in result.interruptions:
            state.approve(item)
        result = await Runner.run(agent, state)
'''
    assert rules(code) == []


def test_sliding_window_that_always_moves_forward_is_bounded():
    code = '''
def aggregate(items, size):
    start = 0
    out = []
    while start < len(items):
        end = min(start + size, len(items))
        resp = client.chat.completions.create(model="m", messages=out + [items[start:end]], max_tokens=10)
        out.append(resp)
        start = max(end, start + 1)
    return out
'''
    assert rules(code) == []
