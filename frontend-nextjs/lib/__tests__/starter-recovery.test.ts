import {
    parseProviderCheckResponse,
    parseStarterCheckResponse,
    STARTER_CHECK_COPY,
    starterRecoveryModel,
    type StarterCheckResult,
} from "../provider-checks";

const successBody = (data: Record<string, unknown> = {}) => ({
    success: true,
    data: {
        status: "ok",
        sample_models: ["model-a"],
        ...data,
    },
});

describe("parseProviderCheckResponse starter alternatives", () => {
    it("accepts a trimmed alternative distinct from the suggestion and adds it once", () => {
        const result = parseProviderCheckResponse(
            true,
            200,
            successBody({
                starter_suggestion: " model-a ",
                starter_alternative: " model-b ",
            }),
            "openai"
        );

        expect(result.kind).toBe("success");
        expect(result.starterSuggestion).toBe("model-a");
        expect(result.starterAlternative).toBe("model-b");
        expect(result.models.filter((model) => model === "model-b")).toHaveLength(1);
        expect(result.models).toEqual(["model-a", "model-b"]);
    });

    it("does not duplicate an alternative already in the vetted models", () => {
        const result = parseProviderCheckResponse(
            true,
            200,
            successBody({
                sample_models: ["model-a", "model-b"],
                starter_suggestion: "model-a",
                starter_alternative: "model-b",
            }),
            "openai"
        );

        expect(result.starterAlternative).toBe("model-b");
        expect(result.models).toEqual(["model-a", "model-b"]);
    });

    it("preserves existing results when the alternative is absent or blank", () => {
        const absent = parseProviderCheckResponse(
            true,
            200,
            successBody({ starter_suggestion: "model-a" }),
            "openai"
        );
        const blank = parseProviderCheckResponse(
            true,
            200,
            successBody({
                starter_suggestion: "model-a",
                starter_alternative: "   ",
            }),
            "openai"
        );

        expect(absent).toEqual({
            kind: "success",
            models: ["model-a"],
            modelCount: null,
            configuredModel: null,
            starterSuggestion: "model-a",
        });
        expect(absent).not.toHaveProperty("starterAlternative");
        expect(blank).toEqual(absent);
    });

    it("omits an alternative equal to the suggestion", () => {
        const result = parseProviderCheckResponse(
            true,
            200,
            successBody({
                starter_suggestion: "model-a",
                starter_alternative: " model-a ",
            }),
            "openai"
        );

        expect(result.starterSuggestion).toBe("model-a");
        expect(result).not.toHaveProperty("starterAlternative");
        expect(result.models).toEqual(["model-a"]);
    });

    it("omits the alternative when the suggestion is not accepted", () => {
        const withoutSuggestion = parseProviderCheckResponse(
            true,
            200,
            successBody({ starter_alternative: "model-b" }),
            "openai"
        );
        const selectionRequired = parseProviderCheckResponse(
            true,
            200,
            successBody({
                starter_suggestion: "model-a",
                starter_alternative: "model-b",
                starter_selection_required: true,
            }),
            "openai"
        );
        const configured = parseProviderCheckResponse(
            true,
            200,
            successBody({
                model: "model-c",
                configured_model_available: true,
                starter_suggestion: "model-a",
                starter_alternative: "model-b",
            }),
            "openai"
        );

        expect(withoutSuggestion).not.toHaveProperty("starterAlternative");
        expect(selectionRequired).not.toHaveProperty("starterSuggestion");
        expect(selectionRequired).not.toHaveProperty("starterAlternative");
        expect(configured).not.toHaveProperty("starterSuggestion");
        expect(configured).not.toHaveProperty("starterAlternative");
        expect(configured.models).toEqual(["model-a", "model-c"]);
    });
});

describe("parseStarterCheckResponse capability eligibility refusal", () => {
    it("maps not_eligible to a distinct actionable result and copy", () => {
        const result = parseStarterCheckResponse(
            false,
            "openai",
            "model-a",
            {
                success: false,
                data: {
                    status: "not_eligible",
                    passed: false,
                    provider: "openai",
                    model: "model-a",
                },
                message: "internal eligibility detail",
            }
        );

        expect(result).toEqual({
            kind: "not_eligible",
            provider: "openai",
            model: "model-a",
        });
        expect(STARTER_CHECK_COPY.not_eligible).not.toEqual(
            STARTER_CHECK_COPY.unavailable
        );
        expect(STARTER_CHECK_COPY.not_eligible.description).toContain(
            "different model"
        );
        expect(STARTER_CHECK_COPY.not_eligible.description).not.toContain(
            "internal eligibility detail"
        );
    });

    it("does not infer eligibility from unavailable or message prose", () => {
        const result = parseStarterCheckResponse(
            false,
            "openai",
            "model-a",
            {
                success: false,
                data: {
                    status: "unavailable",
                    passed: false,
                    provider: "openai",
                    model: "model-a",
                },
                message: "workload capability contract",
            }
        );

        expect(result.kind).toBe("unavailable");
        expect(result.kind).not.toBe("not_eligible");
    });
});

describe("starterRecoveryModel", () => {
    it("returns the alternative for an exact wrong_answer on the selected suggestion", () => {
        const result: StarterCheckResult = {
            kind: "wrong_answer",
            provider: "openrouter",
            model: "model-a",
        };

        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-b",
                result
            )
        ).toBe("model-b");
    });

    it("returns null when the result is absent or not wrong_answer", () => {
        const result: StarterCheckResult = {
            kind: "passed",
            provider: "openrouter",
            model: "model-a",
        };

        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-b",
                null
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-b",
                undefined
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-b",
                result
            )
        ).toBeNull();
    });

    it("returns null when provider or model does not exactly match", () => {
        const result: StarterCheckResult = {
            kind: "wrong_answer",
            provider: "openrouter",
            model: "model-a",
        };

        expect(
            starterRecoveryModel(
                "OpenRouter",
                "model-a",
                "model-a",
                "model-b",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-other",
                "model-a",
                "model-b",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-b",
                { kind: "wrong_answer", provider: "other", model: "model-a" }
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-b",
                { kind: "wrong_answer", provider: "openrouter", model: "other" }
            )
        ).toBeNull();
    });

    it("returns null unless the selected model was the suggestion with a distinct nonempty alternative", () => {
        const result: StarterCheckResult = {
            kind: "wrong_answer",
            provider: "openrouter",
            model: "model-a",
        };

        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-other",
                "model-b",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                null,
                "model-b",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                undefined,
                "model-b",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "   ",
                "model-b",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                null,
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                undefined,
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "   ",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                "model-a",
                result
            )
        ).toBeNull();
        expect(
            starterRecoveryModel(
                "openrouter",
                "model-a",
                "model-a",
                " model-a ",
                result
            )
        ).toBeNull();
    });
});
