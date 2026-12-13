import Layout from "@/components/Layout";
import CodeIDE from "@/components/CodeIDE";
import Seo from "@/components/Seo";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Link } from "wouter";
import { FileText, BookOpen, Code2, Zap, Shield, Layers, Github } from "lucide-react";

const QUICK_HOOK_TVL = `tvl:
  module: corp.support.rag_agent
tvl_version: "1.2"

environment:
  snapshot_id: "2026-09-05T00:00:00Z"

evaluation_set:
  dataset: s3://datasets/support/eval.jsonl

tvars:
  - name: model
    type: enum[str]
    domain: ["gpt-4o-mini", "gpt-4o"]
  - name: retriever.k
    type: int
    domain:
      set: [0, 4, 8]
  - name: tool_choice_policy
    type: enum[str]
    domain: ["no_tools", "retrieve_then_answer"]

constraints:
  structural:
    - when: "tool_choice_policy = 'no_tools'"
      then: "retriever.k = 0"

objectives:
  - name: answer_accuracy
    metric_ref: metrics.answer_accuracy.v1
    direction: maximize
  - name: latency_p95_ms
    metric_ref: metrics.latency_p95_ms.v1
    direction: minimize

promotion_policy:
  dominance: epsilon_pareto
  alpha: 0.05
  min_effect:
    answer_accuracy: 0.01
    latency_p95_ms: 40`;

const TVL_CORE_POINTS = [
  {
    title: "Desired Properties",
    body:
      "What good means and how to measure it. Example: push `answer_accuracy` up while driving `latency_p95_ms` down.",
  },
  {
    title: "Evaluation Examples",
    body:
      "The conversations, traces, or tasks you will test on. In TVL this lives under `evaluation_set`.",
  },
  {
    title: "Agent Design Space",
    body:
      "The allowed models, prompts, tools, retrieval, memory, routing, and orchestration choices. A human or any compatible optimizer may select them.",
  },
  {
    title: "Structural Rules",
    body:
      "Rules between design choices. Example: if the agent is in `no_tools` mode, then retrieval depth must be 0.",
  },
  {
    title: "Acceptance and Certification Scope",
    body:
      "The evidence required before a candidate is accepted, promoted, or used in a scoped certification process.",
  },
];

export default function Home() {
  return (
    <Layout>
      <Seo
        title="TVL | AI Agent Requirements Specification Language"
        description="TVL is a typed specification language for AI agent requirements, agent design spaces, evaluation evidence, verification, and a foundation for scoped certification."
        path="/"
      />
      {/* Hero Section */}
      <section className="relative py-20 md:py-32 overflow-hidden">
        <div className="absolute inset-0 bg-gradient-to-br from-primary/10 via-transparent to-primary/5" />
        <div className="container relative">
          <div className="max-w-4xl mx-auto text-center space-y-8">
            <div className="inline-block px-4 py-2 rounded-full bg-primary/10 border border-primary/20 text-primary text-sm font-medium mb-4">
              AI Agent Requirements and Verification
            </div>
            <h1 className="text-5xl md:text-6xl lg:text-7xl font-bold tracking-tight">
              Tuned Variables Language (TVL)
            </h1>
            <p className="text-xl md:text-2xl text-muted-foreground max-w-2xl mx-auto">
              <strong className="text-foreground">
                AI agents are under-specified.
              </strong>{" "}
              TVL defines what an agent must achieve, which designs are
              allowed, and what evidence is required before a candidate can be
              accepted or used in a scoped certification process.
            </p>
            <div className="flex flex-col sm:flex-row gap-4 justify-center items-center pt-4">
              <Link href="/examples">
                <Button size="lg" className="text-base px-8">
                  <Code2 className="mr-2 h-5 w-5" />
                  View Examples First
                </Button>
              </Link>
              <Link href="/specification">
                <Button size="lg" variant="outline" className="text-base px-8">
                  <FileText className="mr-2 h-5 w-5" />
                  Read Specification
                </Button>
              </Link>
            </div>
          </div>
        </div>
      </section>

      <section className="py-8 md:py-12">
        <div className="container">
          <Card className="border-primary/40 bg-gradient-to-br from-primary/10 to-card/60">
            <CardHeader className="pb-4">
              <CardTitle className="text-2xl md:text-3xl">
                TVL in 2 Minutes
              </CardTitle>
              <CardDescription className="text-base md:text-lg text-foreground/80">
                TVL specifies an agent design space and its desired properties,
                instead of prescribing how to build one particular agent.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
                {TVL_CORE_POINTS.map((item) => (
                  <div
                    key={item.title}
                    className="rounded-lg border border-border/60 bg-background/60 p-4"
                  >
                    <div className="font-semibold mb-2">{item.title}</div>
                    <p className="text-sm text-muted-foreground">{item.body}</p>
                  </div>
                ))}
              </div>
              <p className="text-sm md:text-base text-foreground/80">
                The same contract can be consumed by a human, optimizer,
                evaluator, continuous integration (CI) gate, or certification workflow without making
                the search algorithm part of the language.
              </p>
              <CodeIDE
                code={QUICK_HOOK_TVL}
                language="tvl"
                filename="quick_hook.tvl.yml"
              />
              <div className="flex flex-wrap gap-3">
                <Link href="/examples">
                  <Button>
                    <Code2 className="mr-2 h-4 w-4" />
                    Open Full Examples
                  </Button>
                </Link>
                <Link href="/github">
                  <Button variant="outline">
                    <Github className="mr-2 h-4 w-4" />
                    Tuned Variables Language (TVL) on GitHub
                  </Button>
                </Link>
                <Link href="/book">
                  <Button variant="outline">
                    <BookOpen className="mr-2 h-4 w-4" />
                    Read the book
                  </Button>
                </Link>
              </div>
            </CardContent>
          </Card>
        </div>
      </section>

      {/* Features Section */}
      <section className="py-20 bg-card/50">
        <div className="container">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-8">
            <Card className="border-border/50 bg-card/80 backdrop-blur">
              <CardHeader>
                <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4">
                  <Zap className="h-6 w-6 text-primary" />
                </div>
                <CardTitle>Agent Requirements</CardTitle>
                <CardDescription>
                  Declare the allowed agent choices, required relationships,
                  desired measured properties, and acceptance conditions.
                </CardDescription>
              </CardHeader>
            </Card>

            <Card className="border-border/50 bg-card/80 backdrop-blur">
              <CardHeader>
                <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4">
                  <Shield className="h-6 w-6 text-primary" />
                </div>
                <CardTitle>Type-Safe Specifications</CardTitle>
                <CardDescription>
                  Typed tuned variables (TVARs: settings declared with a name, type, and allowed
                  domain) and deterministic validation keep constraints and promotion gates
                  reviewable before rollout.
                </CardDescription>
              </CardHeader>
            </Card>

            <Card className="border-border/50 bg-card/80 backdrop-blur">
              <CardHeader>
                <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4">
                  <Layers className="h-6 w-6 text-primary" />
                </div>
                <CardTitle>Toward Evidence-Bound Certification</CardTitle>
                <CardDescription>
                  Define the module, candidate, evaluation set, evaluator,
                  evidence, and decision scope needed for a verifiable claim.
                </CardDescription>
              </CardHeader>
            </Card>
          </div>
        </div>
      </section>

      {/* Key Message Callout */}
      <section className="py-16">
        <div className="container">
          <Card className="border-primary/30 bg-gradient-to-br from-primary/5 to-primary/10">
            <CardHeader className="text-center pb-8">
              <CardTitle className="text-3xl md:text-4xl font-bold mb-4">
                The Gap TVL Fills
              </CardTitle>
              <CardDescription className="text-lg md:text-xl max-w-3xl mx-auto text-foreground/80">
                Agent code tells you the ingredients of one agent: which
                model it uses, which prompt it starts from, or which tools are
                connected. That is useful, but it does not define the real
                engineering problem. Agent builders still need to say what the
                objective is, how success will be measured, what examples will
                be used for evaluation, which choices are allowed to vary, and
                which rules must never be violated.{" "}
                <strong className="text-foreground">
                  TVL gives that contract layer a written, checkable form.
                </strong>
                It gives AI engineers one place to declare the admissible agent
                space, desired properties, evaluation contract, and evidence
                required before a candidate is accepted.
              </CardDescription>
            </CardHeader>
          </Card>
        </div>
      </section>

      {/* Resources Section */}
      <section className="py-20">
        <div className="container">
          <div className="text-center mb-12">
            <h2 className="text-3xl md:text-4xl font-bold mb-4">Explore TVL</h2>
            <p className="text-lg text-muted-foreground max-w-2xl mx-auto">
              Start with concrete examples, then go deeper into the
              specification, or read the 13-chapter book.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-8">
            <Link href="/specification">
              <Card className="h-full border-border hover:border-primary/50 transition-all cursor-pointer group">
                <CardHeader>
                  <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4 group-hover:bg-primary/20 transition-colors">
                    <FileText className="h-6 w-6 text-primary" />
                  </div>
                  <CardTitle>Specification</CardTitle>
                  <CardDescription>
                    Explore the complete TVL language specification with syntax,
                    semantics, and type system details.
                  </CardDescription>
                </CardHeader>
              </Card>
            </Link>

            <Link href="/examples">
              <Card className="h-full border-border hover:border-primary/50 transition-all cursor-pointer group">
                <CardHeader>
                  <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4 group-hover:bg-primary/20 transition-colors">
                    <Code2 className="h-6 w-6 text-primary" />
                  </div>
                  <CardTitle>Examples</CardTitle>
                  <CardDescription>
                    Get started quickly with real-world examples and
                    project-ready patterns for AI agent requirements.
                  </CardDescription>
                </CardHeader>
              </Card>
            </Link>

            <Link href="/book">
              <Card className="h-full border-border hover:border-primary/50 transition-all cursor-pointer group">
                <CardHeader>
                  <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4 group-hover:bg-primary/20 transition-colors">
                    <BookOpen className="h-6 w-6 text-primary" />
                  </div>
                  <CardTitle>The book: TVL, Visually</CardTitle>
                  <CardDescription>
                    A short, visual book with runnable examples and a
                    downloadable PDF. 13 chapters, from first spec to running TVL in
                    CI. Chapters 9 to 12 cover the accepted TVL 1.3 specification.
                  </CardDescription>
                </CardHeader>
              </Card>
            </Link>

            <Link href="/github">
              <Card className="h-full border-border hover:border-primary/50 transition-all cursor-pointer group">
                <CardHeader>
                  <div className="w-12 h-12 rounded-lg bg-primary/10 flex items-center justify-center mb-4 group-hover:bg-primary/20 transition-colors">
                    <Github className="h-6 w-6 text-primary" />
                  </div>
                  <CardTitle>Tuned Variables Language (TVL) on GitHub</CardTitle>
                  <CardDescription>
                    Go to the official TVL GitHub repository with the language
                    spec, validators, tools, examples, and source code.
                  </CardDescription>
                </CardHeader>
              </Card>
            </Link>
          </div>
        </div>
      </section>

      {/* CTA Section */}
      <section className="py-20 bg-gradient-to-br from-primary/10 via-primary/5 to-transparent">
        <div className="container">
          <div className="max-w-3xl mx-auto text-center space-y-6">
            <h2 className="text-3xl md:text-4xl font-bold">
              Ready to get started?
            </h2>
            <p className="text-lg text-muted-foreground">
              Specify the agent you want, the designs you will allow, and the
              evidence that a candidate must produce.
            </p>
            <div className="flex flex-col sm:flex-row gap-4 justify-center items-center pt-4">
              <Link href="/examples">
                <Button size="lg" className="text-base px-8">
                  <Code2 className="mr-2 h-5 w-5" />
                  View Examples
                </Button>
              </Link>
            </div>
          </div>
        </div>
      </section>
    </Layout>
  );
}
