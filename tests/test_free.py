"""Free-model selection, request safeguards and matched plans, without network access."""
import unittest

from bench import free, runner


def catalog():
    return [
        {
            "id": model,
            "pricing": {"prompt": "0", "completion": "0"},
            "supported_parameters": ["tools", "tool_choice", "reasoning"],
            "reasoning": {"mandatory": False},
        }
        for model in free.MODELS.values()
    ]


class FreeModelsTests(unittest.TestCase):
    def test_exact_free_models(self):
        self.assertEqual(len(free.MODELS), 2)
        self.assertEqual(len(set(free.MODELS.values())), 2)
        for model in free.MODELS.values():
            self.assertRegex(model, r"^nvidia/[^:]+:free$")
        free.validate(catalog())

    def test_missing_free_model_even_if_paid_version_exists(self):
        for absent in range(len(free.MODELS)):
            entries = catalog()
            entries[absent]["id"] = entries[absent]["id"].removesuffix(":free")
            with self.subTest(absent=absent), self.assertRaises(ValueError):
                free.validate(entries)

    def test_any_nonzero_price_is_disqualifying(self):
        for field in ("prompt", "completion", "request", "internal_reasoning"):
            entries = catalog()
            entries[-1]["pricing"][field] = "0.000000001"
            with self.subTest(field=field), self.assertRaises(ValueError):
                free.validate(entries)

    def test_requires_tools_and_optional_reasoning(self):
        for parameter in ("tools", "reasoning"):
            entries = catalog()
            entries[0]["supported_parameters"].remove(parameter)
            with self.subTest(parameter=parameter), self.assertRaises(ValueError):
                free.validate(entries)
        entries = catalog()
        entries[-1]["reasoning"]["mandatory"] = True
        with self.assertRaises(ValueError):
            free.validate(entries)

    def test_payload_enforces_free_route_and_disables_reasoning(self):
        messages = [{"role": "user", "content": "Inspect the workspace."}]
        overrides = {
            "reasoning": {"enabled": True},
            "provider": {"max_price": {"prompt": 1, "completion": 1, "request": 1}},
        }
        for model in free.MODELS.values():
            for extra in ({}, overrides):
                with self.subTest(model=model, override=bool(extra)):
                    payload = free.free_payload({
                        "model": model, "messages": messages, "tool_choice": "auto", **extra,
                    })
                    self.assertEqual(payload["model"], model)
                    self.assertEqual(payload["messages"], messages)
                    self.assertEqual(payload["tool_choice"], "auto")
                    self.assertEqual(payload["reasoning"], {"enabled": False})
                    for field in ("prompt", "completion", "request"):
                        self.assertEqual(payload["provider"]["max_price"][field], 0)
                    self.assertNotIn("models", payload)

    def test_unapproved_models_and_fallbacks(self):
        model = next(iter(free.MODELS.values()))
        paid = model.removesuffix(":free")
        for other in (paid, "nvidia/unlisted:free", "openrouter/free"):
            with self.subTest(model=other), self.assertRaises(ValueError):
                free.free_payload({"model": other})
        try:
            guarded = free.free_payload({"model": model, "models": [paid]})
        except ValueError:
            return
        self.assertEqual(guarded["model"], model)
        self.assertNotIn("models", guarded)

    def test_plans_pair_every_job_across_four_agents(self):
        plans = free.plans()
        agents = {"baseline": "base", "discovery": "discovery",
                  "compaction": "compaction", "combined": "combined"}
        self.assertEqual(set(plans), set(agents))
        expected = {
            (alias, model, task.parent.name, name, repeat)
            for alias, model in free.MODELS.items()
            for name, task in runner.tasks().items()
            for repeat in (1, 2, 3)
        }
        baseline = plans["baseline"]["jobs"]
        for arm, agent in agents.items():
            with self.subTest(arm=arm):
                plan = plans[arm]
                self.assertEqual(plan["reasoning"], {"enabled": False})
                jobs = plan["jobs"]
                self.assertEqual(len(jobs), 60)
                self.assertEqual(len({j["id"] for j in jobs}), 60)
                self.assertEqual({(j["model"], j["model_id"], j["suite"], j["task"], j["repeat"])
                                  for j in jobs}, expected)
                self.assertEqual(jobs, [dict(j, agent=agent) for j in baseline])
