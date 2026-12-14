# Implementation Brief: Binary Failure Constraints in BoTorch / GPyTorch Bayesian Optimization

## Purpose

Implement support for simulation evaluations that fail before producing a valid objective
value, while still using those failures to improve future Bayesian optimization candidate
selection.

The optimization workflow currently excludes failed evaluations from the objective Gaussian
process. That behavior should remain: a failed evaluation does **not** provide an objective
observation and should not be represented by an arbitrary penalty value in the objective GP.

The new feature should instead:

1. Learn one or more probabilistic binary feasibility models from all applicable attempted evaluations.
2. Preserve the distinction between different failure stages.
3. Weight the objective acquisition value by the predicted probability that a candidate will successfully produce a valid objective.
4. Continue permitting controlled exploration near uncertain feasibility boundaries rather than permanently blacklisting failed regions.

This document is intended as an implementation prompt and design guide for Codex/opencode/claudecode.
It describes the desired architecture and relevant BoTorch / GPyTorch components, but
leaves room to adapt names and integration points to the existing codebase.

---

## Problem Statement

For a parameter vector \(x\), an attempted evaluation can fail in at least two distinct ways:

1. **Setup failure**: geometry creation, meshing, input construction, or another prerequisite fails, so the simulation is never run successfully.
2. **Metric failure**: setup and simulation complete sufficiently to produce output, but calculation of the quantity of interest fails or returns a non-finite value such as `NaN` or `Inf`.

A successful evaluation produces a finite scalar objective value \(y = f(x)\).

The current behavior records failed parameter sets but omits them from GP construction.
This causes the acquisition function to repeatedly recommend candidates in regions where
the objective surrogate predicts improvement but the workflow is unlikely to complete.

The target behavior is to model feasibility separately from the objective:

\[
\alpha_{weighted}(x)
= \alpha_{objective}(x)
  P(S_{setup}=1 \mid x)
  P(S_{metric}=1 \mid S_{setup}=1, x).
\]

For a log-domain acquisition function such as `qLogNoisyExpectedImprovement`, use the
numerically stable equivalent:

\[
\log \alpha_{weighted}(x)
= \log \alpha_{objective}(x)
+ \log P(S_{setup}=1 \mid x)
+ \log P(S_{metric}=1 \mid S_{setup}=1, x).
\]

Probabilities must be clamped away from zero before taking logarithms.

---

## Core Design Decisions

### 1. Do not impute failed objectives

Do not insert failed evaluations into the objective training set using an arbitrary large
penalty, sentinel objective, or transformed `NaN`.

Reasons:

- No objective value was observed.
- A penalty would conflate performance with feasibility.
- The selected penalty scale could distort GP means, variances, kernel length scales, and acquisition behavior.
- Multiple failure types would become indistinguishable.

The objective model must be trained only on evaluations with a valid finite objective.

### 2. Model each failure stage separately

Use at least two binary classifiers:

- `setup_success_model`
- `metric_success_model`

This distinction matters because the two failure mechanisms may have different boundaries,
smoothness, causes, and applicable training populations.

The metric classifier is conditional on setup success. A setup failure does **not** imply
metric failure; the metric was not attempted. Therefore, setup failures must not be added
to the metric-classifier training data as negative labels.

### 3. Use soft feasibility weighting initially

Multiply the objective acquisition utility by predicted feasibility rather than imposing
an immediate hard feasibility cutoff.

Soft weighting:

- steers sampling away from repeatedly failing regions;
- retains some exploration where classifier uncertainty is high;
- reduces the risk that a sparse or initially inaccurate classifier permanently excludes a feasible region.

A hard probability threshold may be added later as a configurable operational policy when
failures are extremely costly, but it should not be the initial default.

### 4. Prefer log-domain weighting with log-EI acquisitions

If the existing workflow uses `qLogExpectedImprovement` or `qLogNoisyExpectedImprovement`,
the wrapper should add log probabilities to the returned log acquisition value.

Do **not** multiply a log acquisition value directly by probabilities. Confirm the
semantic domain of the wrapped acquisition function in tests and comments.

### 5. Keep version-specific API details isolated

BoTorch and GPyTorch APIs evolve. Pin and record the project versions, and isolate
model-construction and acquisition-wrapper logic behind small project-owned interfaces.

Codex/opencode/claudecode should inspect the installed versions before finalizing imports,
constructor arguments, posterior shapes, and training calls.

---

## Recommended Evaluation Data Model

Represent every attempted parameter set with explicit stage status instead of a single
overloaded `FAILED` value.

A conceptual record:

```python
@dataclass
class EvaluationRecord:
    x: Tensor
    setup_succeeded: bool
    simulation_succeeded: bool | None
    metric_succeeded: bool | None
    objective: float | None
    failure_stage: FailureStage | None
    failure_reason: str | None
```

Possible `FailureStage` values:

```python
class FailureStage(Enum):
    SETUP = "setup"
    SIMULATION = "simulation"
    METRIC = "metric"
```

If simulation failure is not currently distinguished from setup or metric failure, the
initial implementation can use only setup and metric categories. However, design the
storage and model registry so a simulation-success classifier can be added without
restructuring the feature.

### Derived training sets

Construct separate tensors using explicit masks.

#### Objective GP

Include only records satisfying all of the following:

- setup succeeded;
- simulation succeeded, if tracked;
- metric succeeded;
- objective is present and finite.

```text
X_objective: [n_objective, d]
Y_objective: [n_objective, 1]
```

#### Setup classifier

Include every attempted point because setup success or failure is observed for every attempt.

```text
X_setup: [n_attempted, d]
y_setup: [n_attempted] or [n_attempted, 1]
```

Labels:

```text
1 = setup succeeded
0 = setup failed
```

#### Metric classifier

Include only points where the workflow reached the metric-computation stage.

```text
X_metric: [n_metric_attempted, d]
y_metric: [n_metric_attempted] or [n_metric_attempted, 1]
```

Labels:

```text
1 = metric returned a valid finite objective
0 = metric computation failed or returned a non-finite objective
```

Do not include setup failures in this dataset.

### Input normalization

All models must use the same parameter-space normalization convention. Prefer one shared
normalization utility based on the known optimization bounds rather than allowing each
conditional dataset to infer different bounds.

A safe pattern is to normalize all parameter vectors to the unit hypercube before
constructing any model, then train all models on those normalized values.

Use `torch.double` unless the existing application has a validated reason to use single
precision.

---

## Objective Model

Continue using the project’s existing BoTorch objective model where possible, typically:

- `botorch.models.SingleTaskGP`
- `gpytorch.mlls.ExactMarginalLogLikelihood`
- `botorch.fit.fit_gpytorch_mll`

The objective GP should receive only valid objective observations.

For a minimization problem, preserve the project’s current convention. BoTorch
acquisition functions generally maximize utility, so common approaches are:

- model `-objective`; or
- use an MC objective / posterior transform that negates the modeled objective.

Do not silently introduce a second sign convention in the constraint feature.

Normalize inputs and standardize objective outputs consistently with current code.
BoTorch documentation recommends normalized covariates and standardized outcomes for
`SingleTaskGP`.

---

## Binary Feasibility Classifiers

### Statistical model

Each success model should be a latent Gaussian process classifier with a Bernoulli
likelihood:

\[
f_c(x) \sim GP(m(x), k(x,x')),
\]

\[
P(y=1 \mid f_c(x)) = \Phi(f_c(x)),
\]

where GPyTorch's `BernoulliLikelihood` uses a probit link and expects labels in `{0, 1}`.

Because the likelihood is non-Gaussian, exact GP marginal-likelihood training is not
applicable. Use variational inference.

### GPyTorch components to rely on

Use or wrap the following concepts:

- `gpytorch.models.ApproximateGP`
- `gpytorch.variational.CholeskyVariationalDistribution`
- `gpytorch.variational.VariationalStrategy`
- `gpytorch.likelihoods.BernoulliLikelihood`
- `gpytorch.mlls.VariationalELBO`
- a mean module such as `gpytorch.means.ConstantMean`
- a covariance module such as `ScaleKernel(MaternKernel(...))` or the project’s established kernel

A Matérn kernel is a reasonable initial default for failure boundaries because it imposes
less smoothness than an RBF kernel. Match automatic relevance determination behavior to
the objective model where appropriate.

### BoTorch integration options

There are two acceptable classifier implementations:

#### Preferred when compatible with the installed BoTorch version

Use `botorch.models.SingleTaskVariationalGP` as the BoTorch-facing approximate GP model,
with a `BernoulliLikelihood` and `VariationalELBO` training loop.

Verify the installed-version constructor and whether the BoTorch wrapper owns an internal
GPyTorch model exposed through `.model`. Avoid relying blindly on an example written for
a different BoTorch version.

#### Fallback / explicit implementation

Implement a small project-owned class that combines:

- GPyTorch `ApproximateGP` for classification;
- BoTorch's `GPyTorchModel` interface, or an equivalent adapter exposing a BoTorch-compatible `posterior` method.

The BoTorch community notebook “BO with Binary Black-box Constraint” is a useful
reference for this pattern. Treat it as a reference rather than code to copy verbatim
because the notebook may target an older development version.

### Classifier training

Use `VariationalELBO` with `num_data` equal to the applicable classifier training-set
size.

A direct optimizer loop is preferred over assuming `fit_gpytorch_mll` will be ideal for
all variational classification cases.

Conceptual loop:

```python
model.train()
likelihood.train()

optimizer = torch.optim.Adam(model.parameters(), lr=learning_rate)
mll = VariationalELBO(likelihood, latent_gp, num_data=len(train_x))

for step in range(max_steps):
    optimizer.zero_grad()
    latent_output = latent_gp(train_x)
    loss = -mll(latent_output, train_y)
    loss.backward()
    optimizer.step()
```

The exact object passed as `latent_gp` depends on whether `SingleTaskVariationalGP` or a
custom `ApproximateGP` wrapper is used.

Implementation requirements:

- Handle zero observations gracefully.
- Handle a training set containing only one class.
- Permit warm-starting from the prior iteration where safe.
- Move model, likelihood, and tensors to the same device and dtype.
- Set both model and likelihood to evaluation mode for prediction.
- Make optimizer settings configurable.
- Seed stochastic components in tests.

### One-class startup behavior

A binary classifier is weakly identified when all observed labels are identical. This is
expected early in optimization.

Do not let this crash the BO loop. Implement a defined fallback, for example:

1. Return a conservative smoothed empirical probability when too few samples or only one class is present; or
2. Train the GP with appropriate priors and probability clipping, but detect numerical failure and fall back; or
3. Use a temporary constant-probability feasibility model until both classes are observed.

The initial constant should be configurable. It may use a Beta-Bernoulli smoothed estimate:

\[
\hat p = \frac{n_{success}+a}{n_{total}+a+b}.
\]

This startup policy is preferable to treating an unseen failure mode as either certainly
feasible or certainly infeasible.

### Probability prediction API

Define one project-owned function with stable shape semantics:

```python
def predict_success_probability(
    classifier: BinaryConstraintModel,
    X: Tensor,
) -> Tensor:
    """Return posterior predictive P(success | X).

    Input shape:  batch_shape x q x d
    Output shape: batch_shape x q
    """
```

For a Bernoulli likelihood with an analytic marginal, the conceptual operation is:

```python
latent_posterior = classifier(X)
p_success = likelihood(latent_posterior).probs
```

Use the predictive distribution that incorporates latent posterior variance. Do not use
only `Phi(latent_mean)` unless intentionally implementing an approximation.

Normalize singleton output dimensions in this helper rather than scattering `squeeze`
operations through acquisition code.

---

## Acquisition Wrapper

### Goal

Wrap an existing objective acquisition function and modify its utility using predicted
setup and metric success probabilities.

The wrapper should be a subclass of BoTorch's `AcquisitionFunction` or another base class
compatible with `optimize_acqf`.

Conceptual interface:

```python
class LogFeasibilityWeightedAcquisition(AcquisitionFunction):
    def __init__(
        self,
        objective_acqf: AcquisitionFunction,
        constraint_models: Sequence[BinaryConstraintModel],
        probability_floor: float = 1e-9,
        probability_exponents: Sequence[float] | None = None,
    ) -> None:
        ...

    def forward(self, X: Tensor) -> Tensor:
        ...
```

### Log-domain behavior

For a wrapped acquisition that returns log utility:

```python
log_utility = objective_acqf(X)

for model, exponent in zip(constraint_models, exponents):
    p = predict_success_probability(model, X)
    p = p.clamp(min=probability_floor, max=1.0)
    log_utility = log_utility + exponent * aggregate_log_probability(p)

return log_utility
```

The default exponent for each constraint is `1.0`.

Probability exponents may later support operational risk tuning:

- exponent greater than 1: more conservative;
- exponent between 0 and 1: less aggressive avoidance.

Do not expose this complexity unless it is easy to configure and test.

### `q = 1` first

The first implementation should explicitly support and thoroughly test `q = 1` candidate
generation.

For `q > 1`, there is a nontrivial policy choice: the wrapper needs the probability that
the batch produces useful outcomes, not merely an accidental broadcasting of marginal
point probabilities.

Possible later policies include:

- probability all batch members succeed: product across `q`;
- expected number of successful useful candidates;
- sequential greedy candidate construction with fantasy updates;
- a Monte Carlo joint-feasibility treatment.

Do not silently claim correct joint batch semantics. Either:

- raise a clear error for `q > 1` in the initial version; or
- implement an explicitly documented approximation.

### Differentiability

`optimize_acqf` requires gradients with respect to `X`.

The entire probability prediction and aggregation path must remain differentiable. Do not
wrap acquisition evaluation in `torch.no_grad()`. Do not detach classifier posterior
means or probabilities.

The classifier model parameters should not receive optimizer updates during candidate
optimization, but the computation graph with respect to `X` must remain intact.

### Module registration

Assign the wrapped acquisition and classifier models as `torch.nn.Module` attributes so
that device transfers and parameter discovery behave correctly. Be careful that the same
model is not registered through multiple conflicting module paths.

### Avoid double transforms

Confirm whether inputs are normalized before model construction or transformed inside
each model. Ensure the acquisition wrapper passes candidate tensors in the representation
expected by every model.

Do not normalize candidates once for the objective acquisition and again for the
classifiers.

---

## BO Loop Integration

At each optimization iteration:

1. Load all evaluation records.
2. Build stage-specific training tensors using explicit masks.
3. Fit or update the objective GP using only valid finite objectives.
4. Fit or update the setup classifier using every attempted point.
5. Fit or update the metric classifier using only metric-attempted points.
6. Construct the existing objective acquisition, preferably `qLogNoisyExpectedImprovement` when observations are noisy.
7. Wrap it with the log feasibility-weighted acquisition.
8. Optimize the wrapper with the existing `optimize_acqf` process.
9. Run the candidate through the staged simulation workflow.
10. Persist stage statuses and failure reasons even when no objective is available.
11. Repeat.

### No valid objective yet

An EI-family acquisition cannot operate normally without sufficient objective data or a
meaningful baseline.

Define a startup policy:

- If there is no valid objective observation, optimize feasibility alone, optionally combined with a space-filling or uncertainty term.
- Once a minimum number of valid objective observations exists, switch to the feasibility-weighted objective acquisition.

A simple initial feasibility-only acquisition can maximize:

\[
\log P(S_{setup}=1 \mid x)
+ \log P(S_{metric}=1 \mid S_{setup}=1,x).
\]

If the metric classifier has no applicable observations, use its startup fallback
probability rather than failing.

---

## Configuration

Add configuration values with conservative defaults:

```yaml
binary_constraints:
  enabled: true
  probability_floor: 1.0e-9
  min_training_points: 4
  startup_prior_alpha: 1.0
  startup_prior_beta: 1.0
  classifier:
    max_steps: 500
    learning_rate: 0.01
    convergence_tolerance: 1.0e-5
    inducing_points: null
    warm_start: true
  acquisition:
    support_q: 1
    setup_exponent: 1.0
    metric_exponent: 1.0
```

Adapt this to the existing configuration system. Do not introduce YAML if the project
uses another mechanism.

---

## Testing Plan

### Unit tests: data partitioning

Construct records spanning all stages and verify:

- setup classifier receives every attempted point;
- metric classifier receives only points that reached metric calculation;
- objective GP receives only finite valid objectives;
- a setup failure is absent from metric labels;
- `NaN`, `Inf`, and `-Inf` objectives are classified as invalid metric outcomes and excluded from the objective GP.

### Unit tests: probability helper

Verify:

- output shape is stable for `batch x q x d` inputs;
- probabilities are finite and in `[0, 1]`;
- no unintended dimension is removed when batch dimensions equal one;
- gradients with respect to `X` exist and are finite;
- model and likelihood evaluation modes are handled correctly.

### Unit tests: acquisition wrapper

Using deterministic mock acquisition and mock probability models, verify:

- log probabilities are added, not multiplied into log utility;
- two constraints produce the sum of two log probabilities;
- probability clipping prevents `log(0)`;
- exponent behavior is correct;
- `q > 1` is rejected or handled according to the documented policy;
- gradients propagate from wrapped output to candidate `X`.

Example identity:

```text
base log utility = log(4)
p_setup = 0.5
p_metric = 0.25
expected wrapped log utility = log(4) + log(0.5) + log(0.25) = log(0.5)
```

### Classifier behavior tests

Use a synthetic low-dimensional failure boundary, for example:

```text
setup succeeds when x0 + x1 < 1.0
metric succeeds when setup succeeds and x0 > 0.2
```

Verify after training that:

- success probability is higher in the corresponding feasible regions;
- probability changes smoothly near the learned boundary;
- optimization of feasibility alone returns a point in a likely feasible region;
- the weighted acquisition avoids a high-objective but repeatedly failing region.

Do not require exact calibrated probabilities in small stochastic tests. Test ordering,
finite values, and broad behavior with fixed seeds.

### Integration test

Create a synthetic objective whose unconstrained optimum lies inside an infeasible
region. Run several BO iterations and compare:

- objective-only BO repeatedly samples failures;
- feasibility-weighted BO reduces repeated failures;
- feasibility-weighted BO still finds good feasible objective values;
- failed evaluations remain absent from objective GP targets.

### Regression tests

When binary constraints are disabled or no classifier is configured, candidate generation
should match the existing objective-only path within numerical tolerance.

---

## Diagnostics and Observability

Log or persist the following for each proposed candidate:

- base objective acquisition value;
- predicted setup-success probability;
- predicted metric-success probability;
- combined success probability;
- weighted acquisition value;
- actual stage outcome;
- failure reason;
- classifier training-set sizes and positive-label fractions.

Useful iteration-level diagnostics:

- number of total attempts;
- number of valid objective observations;
- setup success rate;
- conditional metric success rate;
- number of classifier classes currently observed;
- classifier training loss;
- minimum and maximum predicted probabilities over acquisition restart points.

These diagnostics are important for distinguishing a legitimate learned failure boundary
from model collapse, class imbalance, shape errors, or overconfident probability
estimates.

---

## Expected Initial Limitations

Document these limitations rather than concealing them:

1. The two classifiers are conditionally factored and trained independently.
2. The first version may support only `q = 1` candidate selection.
3. Variational GP probabilities may be poorly calibrated with sparse or highly imbalanced data.
4. Sharp discontinuous failure regions may not be well represented by the initial kernel.
5. A classifier can incorrectly discourage exploration when it has little data; soft weighting and startup priors mitigate but do not eliminate this risk.
6. Strict safe optimization is not provided. A low predicted failure probability is not a guarantee of success.

---

## Suggested Code Organization

Adapt names to the existing repository, but keep responsibilities separated:

```text
bayesopt/
  models/
    objective.py
    binary_constraint.py
  acquisition/
    feasibility_weighted.py
  data/
    evaluation_records.py
    training_sets.py
  optimization/
    candidate_generation.py
  tests/
    test_binary_constraint_data.py
    test_binary_constraint_model.py
    test_feasibility_weighted_acquisition.py
    test_constrained_bo_integration.py
```

Suggested interfaces:

```python
class BinaryConstraintModel(Protocol):
    def predict_probability(self, X: Tensor) -> Tensor: ...


def build_constraint_training_sets(
    records: Sequence[EvaluationRecord],
) -> ConstraintTrainingSets: ...


def fit_binary_constraint_model(
    train_x: Tensor,
    train_y: Tensor,
    bounds: Tensor,
    config: BinaryConstraintConfig,
    previous_state: Mapping[str, Tensor] | None = None,
) -> BinaryConstraintModel: ...


def build_feasibility_weighted_acquisition(
    objective_acqf: AcquisitionFunction,
    setup_model: BinaryConstraintModel,
    metric_model: BinaryConstraintModel,
    config: AcquisitionConstraintConfig,
) -> AcquisitionFunction: ...
```

---

## Acceptance Criteria

The feature is complete when:

1. Failed parameter sets remain excluded from objective GP targets.
2. Setup failures are used as negative setup-classifier observations.
3. Metric failures are used as negative metric-classifier observations only when the metric was attempted.
4. Candidate acquisition incorporates posterior predictive success probabilities from both classifiers.
5. Log-domain acquisition weighting is mathematically and numerically correct.
6. Candidate optimization remains differentiable with respect to `X`.
7. Startup cases with no failures, no successes, one observed class, or no valid objective do not crash.
8. The implementation has an explicit and tested `q`-batch policy.
9. Feature-disable behavior preserves the existing objective-only optimization path.
10. A synthetic constrained-optimization integration test demonstrates fewer repeated failures than objective-only BO.

---

## Implementation Guidance for Codex/opencode/claudecode

Before editing code:

1. Inspect the repository’s installed / pinned versions of PyTorch, BoTorch, and GPyTorch.
2. Locate the existing objective GP construction, acquisition construction, `optimize_acqf` invocation, evaluation-result schema, and failure handling.
3. Identify whether candidate tensors are already normalized and whether the objective is negated for minimization.
4. Identify whether the current acquisition returns ordinary utility or log utility.
5. Determine current batch size `q` and do not introduce unsupported batch semantics silently.
6. Review current model checkpointing and warm-start behavior.

During implementation:

- Prefer small composable classes over embedding classifier logic directly in the optimization loop.
- Add type annotations and tensor-shape docstrings.
- Add assertions with actionable messages at model/acquisition boundaries.
- Keep classifier-specific fitting separate from exact-GP fitting.
- Preserve differentiability through the wrapper.
- Avoid arbitrary objective penalties for failures.
- Do not copy a historical BoTorch notebook verbatim without reconciling it with installed APIs.

When finished:

- Run focused unit tests first.
- Run the synthetic constrained-BO integration test.
- Run the repository’s existing BO regression tests.
- Summarize any version-specific deviations from this plan in code comments or implementation notes.

---

## Primary API References

These references describe the relevant concepts and current APIs. Verify them against the versions pinned by the repository.

- BoTorch constraints overview: <https://botorch.org/docs/constraints>
- BoTorch constrained closed-loop tutorial: <https://botorch.org/docs/tutorials/closed_loop_botorch_only>
- BoTorch community notebook for binary black-box constraints: <https://botorch.org/docs/notebooks_community/clf_constrained_bo>
- BoTorch approximate GP / `SingleTaskVariationalGP` API source: <https://botorch.readthedocs.io/en/stable/_modules/botorch/models/approximate_gp.html>
- GPyTorch `BernoulliLikelihood`: <https://docs.gpytorch.ai/en/stable/likelihoods.html#bernoullilikelihood>
- GPyTorch variational and approximate GP examples: <https://docs.gpytorch.ai/en/stable/examples/04_Variational_and_Approximate_GPs/index.html>
- GPyTorch `VariationalELBO`: <https://docs.gpytorch.ai/en/stable/marginal_log_likelihoods.html#variationalelbo>

