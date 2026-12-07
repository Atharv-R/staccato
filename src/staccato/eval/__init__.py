"""The eval: the same prompts, run the same way for every model, scored from the run log.

cases     the prompt set (eval/prompts.jsonl), each with what the plan must contain
runner    runs the planner on every prompt; resumes where it stopped
baseline  a template generator with no LLM, to compare against
score     checks each run against its prompt's expectations
report    turns every scored run into eval/RESULTS.md
"""
