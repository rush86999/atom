import React from "react";
import { render, screen, fireEvent, waitFor, act } from "@testing-library/react";
import NewSkillPage from "@/pages/admin/skills/new";
import { useSession } from "next-auth/react";
import { readSkillCreationIntent } from "@/lib/skill-package-create";

jest.mock("@/lib/api", () => ({ apiClient: {
  fetch: (path: string, options: any) => global.fetch(path, options),
} }));

jest.mock("next-auth/react", () => ({
  useSession: jest.fn(),
  signIn: jest.fn(),
  getSession: jest.fn(),
}));

// The catalogue is covered by its own suite; here we only verify the admin
// page hosts it and bumps its refresh signal after a successful create.
jest.mock("@/components/admin/skills/SkillPackageList", () => ({
  SkillPackageList: ({ refreshSignal }: { refreshSignal?: number }) => (
    <div
      data-testid="skill-package-list"
      data-refresh-signal={String(refreshSignal ?? 0)}
    />
  ),
}));

describe("NewSkillPage", () => {
  const mockFetch = jest.fn();

  beforeEach(() => {
    jest.clearAllMocks();
    sessionStorage.clear();
    (useSession as jest.Mock).mockReturnValue({
      data: { user: { id: "skill-admin" }, backendToken: "backend-token-123" },
      status: "authenticated",
    });
    global.fetch = mockFetch;
  });

  describe("Component Import/Export", () => {
    it("should render the Skill Builder page", () => {
      render(<NewSkillPage />);
      expect(
        screen.getByRole("heading", { name: /skill builder/i })
      ).toBeInTheDocument();
      expect(
        screen.getByPlaceholderText("e.g., data-scraper")
      ).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: /create skill package/i })
      ).toBeInTheDocument();
      expect(screen.getByTestId("skill-package-list")).toHaveAttribute(
        "data-refresh-signal",
        "0"
      );
    });
  });

  describe("Capabilities input", () => {
    it("should render capability badges as they are typed", () => {
      render(<NewSkillPage />);

      fireEvent.change(
        screen.getByPlaceholderText("scrape, interactions"),
        { target: { value: "scrape, interactions, " } }
      );

      expect(screen.getByText("scrape")).toBeInTheDocument();
      expect(screen.getByText("interactions")).toBeInTheDocument();
    });
  });

  describe("Form submission", () => {
    it("should POST skill payload with backend token and show success", async () => {
      mockFetch.mockImplementation(async (url, options) => {
        const operationId = new URL(String(url), 'http://localhost').searchParams.get('operation_id');
        const payload = JSON.parse(options.body);
        const verification = { status: 'verified', effect: 'committed', audit_id: operationId };
        return { ok: true, status: 200, json: async () => ({ success: true,
          data: { success: true, name: payload.name, requested_name: payload.name, actor_id: payload.expected_actor_id,
                  operation_id: operationId, audit_id: operationId, verification },
          metadata: { operation_id: operationId, audit_id: operationId, verification } }) };
      });

      render(<NewSkillPage />);

      fireEvent.change(screen.getByPlaceholderText("e.g., data-scraper"), {
        target: { value: "data-scraper" },
      });
      fireEvent.change(screen.getByPlaceholderText("What does this skill do?"), {
        target: { value: "Scrapes web pages" },
      });
      fireEvent.change(screen.getByPlaceholderText("Tell the agent how to use this skill..."), {
        target: { value: "Call it to scrape data" },
      });
      fireEvent.change(screen.getByPlaceholderText("scrape, interactions"), {
        target: { value: "scrape, interactions" },
      });
      fireEvent.change(screen.getByDisplayValue("script.py"), {
        target: { value: "main.py" },
      });

      fireEvent.click(
        screen.getByRole("button", { name: /create skill package/i })
      );

      await waitFor(() => {
        expect(mockFetch).toHaveBeenCalledTimes(1);
      });

      const [url, options] = mockFetch.mock.calls[0];
      expect(new URL(String(url), "http://localhost").pathname).toBe("/api/admin/skills/");
      expect(options.retry).toBe(false);
      expect(options.method).toBe("POST");
      expect(options.headers).toEqual({
        "Content-Type": "application/json",
        Authorization: "Bearer backend-token-123",
      });

      const payload = JSON.parse(options.body);
      expect(payload.name).toBe("data-scraper");
      expect(payload.expected_actor_id).toBe("skill-admin");
      expect(payload.description).toBe("Scrapes web pages");
      expect(payload.instructions).toBe("Call it to scrape data");
      expect(payload.capabilities).toEqual(["scrape", "interactions"]);
      expect(Object.keys(payload.scripts)).toEqual(["main.py"]);

      await waitFor(() => {
        expect(
          screen.getByText("Skill 'data-scraper' created successfully")
        ).toBeInTheDocument();
      });
      // The published catalogue re-reads after a successful create.
      expect(screen.getByTestId("skill-package-list")).toHaveAttribute(
        "data-refresh-signal",
        "1"
      );
    });

    it("keeps an unverified backend error unresolved", async () => {
      mockFetch.mockResolvedValue({
        ok: false,
        status: 400,
        json: async () => ({ detail: "Skill name already exists" }),
      });

      render(<NewSkillPage />);

      fireEvent.change(screen.getByPlaceholderText("e.g., data-scraper"), {
        target: { value: "dup-skill" },
      });
      fireEvent.change(screen.getByPlaceholderText("What does this skill do?"), {
        target: { value: "Description" },
      });
      fireEvent.change(screen.getByPlaceholderText("Tell the agent how to use this skill..."), {
        target: { value: "Usage instructions" },
      });

      fireEvent.click(
        screen.getByRole("button", { name: /create skill package/i })
      );

      await waitFor(() => {
        expect(screen.getByText(/Creation is not confirmed/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /create skill package/i })).toBeDisabled();
      });
      expect(
        screen.queryByText(/created successfully/)
      ).not.toBeInTheDocument();
    });

    it("retains original identity after network failure", async () => {
      mockFetch.mockRejectedValue(new Error("Failed to fetch"));

      render(<NewSkillPage />);

      fireEvent.change(screen.getByPlaceholderText("e.g., data-scraper"), {
        target: { value: "net-skill" },
      });
      fireEvent.change(screen.getByPlaceholderText("What does this skill do?"), {
        target: { value: "Description" },
      });
      fireEvent.change(screen.getByPlaceholderText("Tell the agent how to use this skill..."), {
        target: { value: "Usage instructions" },
      });

      fireEvent.click(
        screen.getByRole("button", { name: /create skill package/i })
      );

      await waitFor(() => {
        expect(screen.getByText(/Confirmation was lost/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: /create skill package/i })).toBeDisabled();
      });
    });
  });

  describe("Security scan", () => {
    it("should run a security scan and show safe results", async () => {
      mockFetch.mockImplementation((url: string) => {
        if (url === "/api/protection/scan") {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({ is_safe: true, findings: [] }),
          });
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ success: true }),
        });
      });

      render(<NewSkillPage />);

      fireEvent.click(screen.getByRole("button", { name: /scan skill/i }));

      await waitFor(() => {
        const scanCall = mockFetch.mock.calls.find(
          ([url]: [string]) => url === "/api/protection/scan"
        );
        expect(scanCall).toBeTruthy();
      });

      await waitFor(() => {
        expect(screen.getByText("No Threats Detected")).toBeInTheDocument();
      });
    });
  });
  it('does not announce creation from HTTP200 without a verified receipt', async () => {
    mockFetch.mockResolvedValue({ ok: true, status: 200, json: async () => ({ success: true }) });
    render(<NewSkillPage />);
    fireEvent.change(screen.getByPlaceholderText("e.g., data-scraper"), { target: { value: "unverified-skill" } });
    fireEvent.change(screen.getByPlaceholderText("What does this skill do?"), { target: { value: "Synthetic" } });
    fireEvent.change(screen.getByPlaceholderText("Tell the agent how to use this skill..."), { target: { value: "Read supplied data" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /create skill package/i }));
      await Promise.resolve(); await Promise.resolve();
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("Skill 'unverified-skill' created successfully")).not.toBeInTheDocument();
    expect(screen.getByTestId("skill-package-list")).toHaveAttribute("data-refresh-signal", "0");
  });

  const fillCreation = (name = 'recover-skill') => {
    fireEvent.change(screen.getByPlaceholderText("e.g., data-scraper"), { target: { value: name } });
    fireEvent.change(screen.getByPlaceholderText("What does this skill do?"), { target: { value: "Synthetic draft" } });
    fireEvent.change(screen.getByPlaceholderText("Tell the agent how to use this skill..."), { target: { value: "Synthetic private instructions" } });
  };
  const receipt = (intent: any, changes: Record<string, any> = {}) => {
    const verification = { status: 'already_applied', effect: 'committed', audit_id: intent.operationId };
    return new Response(JSON.stringify({ success: true,
      data: { success: true, name: intent.requestedName, requested_name: intent.requestedName,
        actor_id: intent.actorId, operation_id: intent.operationId, audit_id: intent.operationId, verification, ...changes },
      metadata: { operation_id: intent.operationId, audit_id: intent.operationId, verification } }), {status:200});
  };

  it('retains a minimal original intent across remount and recovers without another creation POST', async () => {
    mockFetch.mockRejectedValueOnce(new Error('Synthetic lost confirmation'));
    const mounted=render(<NewSkillPage />);fillCreation();
    fireEvent.click(screen.getByRole('button', {name:/create skill package/i}));
    await screen.findByText(/Confirmation was lost/);
    const intent=readSkillCreationIntent('skill-admin')!;
    expect(Object.keys(intent).sort()).toEqual(['actorId','operationId','requestedName','version']);
    expect(JSON.stringify(intent)).not.toContain('Synthetic private instructions');
    expect(JSON.stringify(intent)).not.toContain('backend-token');
    mounted.unmount();render(<NewSkillPage />);
    const check=await screen.findByRole('button',{name:'Check original creation'});
    expect(screen.getByRole('button',{name:/create skill package/i})).toBeDisabled();
    mockFetch.mockResolvedValueOnce(receipt(intent));
    fireEvent.click(check);
    await screen.findByText("Skill 'recover-skill' created successfully");
    expect(mockFetch).toHaveBeenCalledTimes(2);
    const [url,options]=mockFetch.mock.calls[1];
    expect(decodeURIComponent(new URL(url,'http://localhost').pathname)).toBe('/api/admin/skills/operations/'+intent.operationId);
    expect(new URL(url,'http://localhost').searchParams.get('expected_actor_id')).toBe('skill-admin');
    expect(String(url)).toContain(encodeURIComponent(intent.operationId));
    expect(options.method).toBe('GET');expect(options.retry).toBe(false);expect(options.body).toBeUndefined();
    expect(readSkillCreationIntent('skill-admin')).toBeNull();
  });

  it.each(['actor_id','requested_name','operation_id','audit_id'])('does not certify a mismatched %s', async (field) => {
    mockFetch.mockImplementation(async () => {
      const intent=readSkillCreationIntent('skill-admin')!;
      return receipt(intent,{[field]:'different'});
    });
    render(<NewSkillPage />);fillCreation();
    fireEvent.click(screen.getByRole('button',{name:/create skill package/i}));
    await screen.findByText(/Creation is not confirmed/);
    expect(screen.queryByText(/created successfully/)).not.toBeInTheDocument();
    expect(readSkillCreationIntent('skill-admin')).not.toBeNull();
    expect(screen.getByTestId('skill-package-list')).toHaveAttribute('data-refresh-signal','0');
  });

  it('clears only a correlated confirmed-no-effect refusal', async () => {
    mockFetch.mockImplementation(async () => {
      const intent=readSkillCreationIntent('skill-admin')!;
      return new Response(JSON.stringify({detail:{operation_id:intent.operationId,
        verification:{status:'not_applied',effect:'none'},error:{code:'PUBLICATION_REFUSED'}}}),{status:409});
    });
    render(<NewSkillPage />);fillCreation();
    fireEvent.click(screen.getByRole('button',{name:/create skill package/i}));
    await screen.findByText(/The package was not created/);
    expect(readSkillCreationIntent('skill-admin')).toBeNull();
    expect(screen.getByRole('button',{name:/create skill package/i})).not.toBeDisabled();
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it('does not dispatch if its original identity cannot be retained', async () => {
    const storage=jest.spyOn(Storage.prototype,'setItem').mockImplementation(()=>{throw new Error('Synthetic unavailable storage');});
    try {
      render(<NewSkillPage />);fillCreation();
      fireEvent.click(screen.getByRole('button',{name:/create skill package/i}));
      await screen.findByText(/Could not start a new creation/);
      expect(mockFetch).not.toHaveBeenCalled();
    } finally {storage.mockRestore();}
  });

  it('does not expose an old draft or certify an unseen old-user response after account switch', async () => {
    let resolve!: (response: Response) => void;
    mockFetch.mockImplementationOnce(()=>new Promise<Response>(done=>{resolve=done;}));
    const mounted=render(<NewSkillPage />);fillCreation('old-user-skill');
    fireEvent.click(screen.getByRole('button',{name:/create skill package/i}));
    await waitFor(()=>expect(mockFetch).toHaveBeenCalledTimes(1));
    const intent=readSkillCreationIntent('skill-admin')!;
    (useSession as jest.Mock).mockReturnValue({data:{user:{id:'peer-admin'},backendToken:'synthetic-peer'},status:'authenticated'});
    mounted.rerender(<NewSkillPage />);
    expect(screen.getByPlaceholderText('Tell the agent how to use this skill...')).toHaveValue('');
    await act(async()=>{resolve(receipt(intent));await Promise.resolve();});
    expect(screen.queryByText(/created successfully/)).not.toBeInTheDocument();
    expect(readSkillCreationIntent('skill-admin')?.operationId).toBe(intent.operationId);
    expect(readSkillCreationIntent('peer-admin')).toBeNull();
    expect(screen.getByTestId('skill-package-list')).toHaveAttribute('data-refresh-signal','0');
  });

  it('settles a proven pending receipt without resubmitting source or calling creation again', async () => {
    mockFetch.mockRejectedValueOnce(new Error('Synthetic lost confirmation'));
    render(<NewSkillPage />);fillCreation();
    fireEvent.click(screen.getByRole('button',{name:/create skill package/i}));
    await screen.findByText(/Confirmation was lost/);
    const intent=readSkillCreationIntent('skill-admin')!;
    mockFetch.mockResolvedValueOnce(new Response(JSON.stringify({detail:{
      operation_id:intent.operationId,audit_id:intent.operationId,can_reconcile:true,
      verification:{status:'committed_unverified',effect:'committed',audit_id:intent.operationId}
    }}),{status:503}));
    mockFetch.mockResolvedValueOnce(receipt(intent));
    fireEvent.click(screen.getByRole('button',{name:'Check original creation'}));
    await screen.findByText("Skill 'recover-skill' created successfully");
    expect(mockFetch).toHaveBeenCalledTimes(3);
    const [url,options]=mockFetch.mock.calls[2];
    expect(decodeURIComponent(new URL(url,'http://localhost').pathname)).toBe('/api/admin/skills/operations/'+intent.operationId+'/reconcile');
    expect(options.method).toBe('POST');expect(options.retry).toBe(false);expect(options.body).toBeUndefined();
    expect(mockFetch.mock.calls.filter(([path])=>new URL(path,'http://localhost').pathname==='/api/admin/skills/')).toHaveLength(1);
  });

  it('synchronously refuses a second submit while the original request is in flight', async () => {
    let resolve!: (response: Response) => void;
    mockFetch.mockImplementationOnce(()=>new Promise<Response>(done=>{resolve=done;}));
    render(<NewSkillPage />);fillCreation();
    const form=screen.getByRole('button',{name:/create skill package/i}).closest('form')!;
    fireEvent.submit(form);fireEvent.submit(form);
    expect(mockFetch).toHaveBeenCalledTimes(1);
    const intent=readSkillCreationIntent('skill-admin')!;
    await act(async()=>{resolve(receipt(intent));await Promise.resolve();});
    await screen.findByText("Skill 'recover-skill' created successfully");
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('skill-package-list')).toHaveAttribute('data-refresh-signal','1');
  });

  it('allows review after a correlated pre-effect security refusal', async () => {
    mockFetch.mockImplementation(async()=>{
      const intent=readSkillCreationIntent('skill-admin')!;
      return new Response(JSON.stringify({detail:{operation_id:intent.operationId,
        verification:{status:'refused',effect:'none'},error:{code:'PERMISSION_DENIED'}}}),{status:403});
    });
    render(<NewSkillPage />);fillCreation();
    fireEvent.click(screen.getByRole('button',{name:/create skill package/i}));
    await screen.findByText(/Security review refused this package/);
    expect(readSkillCreationIntent('skill-admin')).toBeNull();
    expect(screen.getByRole('button',{name:/create skill package/i})).not.toBeDisabled();
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

});
