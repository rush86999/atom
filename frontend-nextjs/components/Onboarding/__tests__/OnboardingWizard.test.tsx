/**
 * OnboardingWizard component tests.
 *
 * Covers the 4-step flow: Welcome → Profile → Connect (Ollama probe + API key
 * cards) → Ready, plus explicit provider catalogue checks, the skip/no-probe
 * path, onboarding completion and failure surfaces.
 * fetch is mocked per-test; the toast hook is mocked to record calls.
 */
import React from 'react';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { useRouter } from 'next/router';
import { createBrowserSample } from '@/lib/browser-sample';
import { OnboardingWizard } from '../OnboardingWizard';

const mockToast = { toast: jest.fn(), dismiss: jest.fn(), toasts: [] as any[] };
jest.mock('@/components/ui/use-toast', () => ({
  useToast: () => mockToast,
  ToastProvider: ({ children }: { children: any }) => children,
}));
jest.mock('@/lib/browser-sample', () => ({
  createBrowserSample: jest.fn(),
}));
jest.mock('next/router', () => ({
  useRouter: jest.fn(),
}));

const mockCreateBrowserSample = createBrowserSample as jest.Mock;
const mockUseRouter = useRouter as jest.Mock;
const mockPush = jest.fn();

const API_BASE = 'http://localhost:8000';

const mockOnUpdate = jest.fn();
const mockOnClose = jest.fn();

interface RouteMock {
  match: string;
  res: () => { ok: boolean; status?: number; json?: any };
}

const mockFetch = (routes: RouteMock[]) => {
  (global.fetch as jest.Mock) = jest.fn((url: string) => {
    const route = routes.find((r) => String(url).includes(r.match));
    const r = route ? route.res() : { ok: false, status: 404, json: {} };
    return Promise.resolve({
      ok: r.ok,
      status: r.status ?? 200,
      json: async () => r.json ?? {},
    });
  });
};

const renderWizard = (user: any = { first_name: 'Ada' }) => {
  return render(
    <OnboardingWizard isOpen onClose={mockOnClose} user={user} onUpdate={mockOnUpdate} />
  );
};

describe('OnboardingWizard', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreateBrowserSample.mockReset();
    mockPush.mockReset();
    mockUseRouter.mockReturnValue({ push: mockPush });
    window.localStorage.setItem('token', 'onboarding-test-token');
    mockFetch([
      { match: '/api/onboarding/probe-ollama', res: () => ({ ok: false, status: 200 }) },
    ]);
  });

  const goToReadyWithApiKey = async (provider = 'openai', key = 'sk-1234567890') => {
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.change(screen.getByRole('combobox'), { target: { value: provider } });
    fireEvent.change(screen.getByPlaceholderText(/sk-|API key/), {
      target: { value: key },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save key & continue/i }));
    await screen.findByText('Saved — not verified');
  };

  const goToReadyWithCatalogue = async () => {
    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));
    await screen.findByText('Model catalogue available');
  };

  const goToReadyWithOllama = async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: { data: { reachable: true, model_status: 'available' } },
        }),
      },
      { match: '/api/ai/providers/ollama/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/ollama/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: { ok: true, status: 'ok', sample_models: ['llama3'] },
          },
        }),
      },
      {
        match: '/api/ai/providers/ollama/starter-check',
        res: () => ({
          ok: true,
          json: {
            success: false,
            data: {
              status: 'wrong_answer',
              passed: false,
              provider: null,
              model: null,
            },
          },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Enable Ollama/i }));
    await screen.findByRole('heading', { name: /Workspace ready/i });
  };

  it('renders the welcome step with the user first name', () => {
    renderWizard();
    expect(screen.getByRole('heading', { name: /Welcome to Atom/i })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: /Hello, Ada!/i })).toBeInTheDocument();
  });

  it('falls back to a generic greeting without a first name', () => {
    renderWizard({});
    expect(screen.getByRole('heading', { name: /Hello, there!/i })).toBeInTheDocument();
  });

  it('walks through Profile and Connect steps and prefills the role', async () => {
    renderWizard({ first_name: 'Ada', specialty: 'Developer' });
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    expect(screen.getByText('Tell us about yourself')).toBeInTheDocument();
    expect((screen.getByLabelText(/primary role/i) as HTMLInputElement).value).toBe('Developer');

    fireEvent.change(screen.getByLabelText(/primary role/i), { target: { value: 'Marketer' } });
    fireEvent.change(screen.getByLabelText(/what work do you want help with first/i), { target: { value: 'Lead processing' } });
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    expect(screen.getByText('Connect Your Intelligence')).toBeInTheDocument();
  });

  it('offers the bundled sample without a key and explains approved API use and cost', () => {
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(screen.getByText('Start with the bundled sample')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Set up without a model/i })
    ).toBeInTheDocument();
    expect(screen.getByText('make sample')).toBeInTheDocument();
    expect(screen.getByText(/232,990\.00/)).toBeInTheDocument();
    expect(screen.getByText('Enter an API key')).toBeInTheDocument();
    expect(screen.getByText(/approved for your data/i)).toBeInTheDocument();
    expect(screen.getByText(/usage may incur provider costs/i)).toBeInTheDocument();
    expect(screen.queryByText(/free/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/no billing/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/fully on your machine/i)).not.toBeInTheDocument();
  });

  it('sets up without a model and shows sample instructions without provider or starter requests', () => {
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    fireEvent.click(
      screen.getByRole('button', { name: /Set up without a model/i })
    );
    expect(screen.getByRole('heading', { name: /Workspace ready/i })).toBeInTheDocument();
    expect(screen.getByText('make sample')).toBeInTheDocument();
    expect(screen.getByText(/232,990\.00/)).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /Read the first-use guide/i })
    ).toHaveAttribute('href', 'https://github.com/rush86999/atom#try-atom-locally');
    expect(
      screen.getByText(/Finishing setup saves your choices/i)
    ).toHaveTextContent(/does not run or send anything/i);

    const calls = (global.fetch as jest.Mock).mock.calls.map(([url]) => String(url));
    expect(calls.some((url) => url.includes('/keys'))).toBe(false);
    expect(calls.some((url) => url.includes('/test'))).toBe(false);
    expect(calls.some((url) => url.includes('/starter-check'))).toBe(false);
  });

  it('keeps the Back button hidden on the first step and functional later', () => {
    renderWizard();
    const back = screen.getByRole('button', { name: /Back/i });
    expect(back).toBeDisabled();
    expect(back.className).toContain('invisible');

    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Back/i }));
    expect(screen.getByRole('heading', { name: /Hello, Ada!/i })).toBeInTheDocument();
  });

  it('probes Ollama on the Connect step and shows the 1-click enable card when detected', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: true, json: { data: { reachable: true } } }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(await screen.findByText('Detected')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Enable Ollama/i })
    ).toBeInTheDocument();
  });

  it('shows idle cold start guidance and rechecks to running without saving or enabling', async () => {
    let probeCalls = 0;
    const probeRes = () => {
      probeCalls += 1;
      return {
        ok: true,
        json: {
          data: {
            model_status: 'available',
            runtime_status: probeCalls === 1 ? 'idle' : 'running',
          },
        },
      };
    };
    mockFetch([
      { match: '/api/onboarding/probe-ollama', res: probeRes },
      { match: '/api/onboarding/probe-ollama', res: probeRes },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Enable Ollama/i })
      ).toBeInTheDocument();
    });
    expect(screen.getByText(/No chat model is loaded/i)).toBeInTheDocument();
    expect(screen.getByText(/first reply can take longer/i)).toBeInTheDocument();
    expect(screen.getByText('Prepare a local model')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Prepare a local model'));
    expect(screen.getByText(/On the Ollama host/i)).toBeInTheDocument();
    expect(screen.getByText(/ollama list/i)).toBeInTheDocument();
    expect(
      screen.getByText(/already installed approved model/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/ollama ps/i)).toBeInTheDocument();
    expect(screen.getByText(/for its context/i)).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole('button', { name: /Check again/i, hidden: true })
    );

    await waitFor(() => {
      expect(screen.getByText(/A chat model is loaded/i)).toBeInTheDocument();
    });
    expect(
      screen.getByText(/Check a sample before starting real work/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/No chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Prepare a local model')).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Enable Ollama/i })
    ).toBeInTheDocument();
    expect(probeCalls).toBe(2);
  });

  it('prepares the spreadsheet planner from cold status and shows ready sample guidance', async () => {
    localStorage.setItem('token', 'test-token');
    let prepareCalls = 0;
    let probeCalls = 0;
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => {
          probeCalls += 1;
          return {
            ok: true,
            json: {
              data: {
                model_status: 'available',
                runtime_status: 'running',
                planner_status: 'cold',
              },
            },
          };
        },
      },
      {
        match: '/api/onboarding/prepare-ollama-planner',
        res: () => {
          prepareCalls += 1;
          return {
            ok: true,
            json: { data: { planner_status: 'ready' } },
          };
        },
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
      ).toBeInTheDocument();
    });
    expect(screen.queryByText(/No chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/A chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.getByText(/For multi-step spreadsheets/i)).toBeInTheDocument();
    expect(screen.getByText(/load Qwen2\.5 Coder 14B locally/i)).toBeInTheDocument();
    expect(screen.getByText(/may take several minutes/i)).toBeInTheDocument();
    expect(screen.getByText(/substantial memory/i)).toBeInTheDocument();
    expect(screen.getByText(/Ollama keeps it loaded for 10 minutes after use/i)).toBeInTheDocument();
    expect(screen.getByText(/sends no work data and leaves your model preferences unchanged/i)).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    );

    await waitFor(() => {
      expect(screen.getByText(/Qwen2\.5 Coder 14B is loaded for spreadsheet planning/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Try a sample and check which model answered/i)).toBeInTheDocument();
    expect(screen.queryByText(/qualified/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Prepare spreadsheet planner/i })
    ).not.toBeInTheDocument();
    expect(prepareCalls).toBe(1);
    expect(probeCalls).toBe(1);

    const prepareCall = (global.fetch as jest.Mock).mock.calls.find(([url]) =>
      String(url).includes('/api/onboarding/prepare-ollama-planner')
    );
    expect(prepareCall?.[1]).toEqual({
      method: 'POST',
      headers: { Authorization: 'Bearer test-token' },
    });
    localStorage.removeItem('token');
  });

  it('shows a safe message when planner prep is not ready and lets the user check again via probe', async () => {
    localStorage.setItem('token', 'test-token');
    let prepareCalls = 0;
    let probeCalls = 0;
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => {
          probeCalls += 1;
          return {
            ok: true,
            json: {
              data: {
                model_status: 'available',
                runtime_status: 'idle',
                planner_status: probeCalls === 1 ? 'cold' : 'ready',
              },
            },
          };
        },
      },
      {
        match: '/api/onboarding/prepare-ollama-planner',
        res: () => {
          prepareCalls += 1;
          return {
            ok: true,
            json: {
              data: {
                planner_status: 'cold',
                error: 'raw secret failure',
              },
            },
          };
        },
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
      ).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    );

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/could not be prepared/i);
    });
    expect(screen.queryByText(/raw secret failure/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Qwen2\.5 Coder 14B is loaded for spreadsheet planning/i)).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    ).toBeEnabled();
    expect(prepareCalls).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: /Check again/i }));

    await waitFor(() => {
      expect(screen.getByText(/Qwen2\.5 Coder 14B is loaded for spreadsheet planning/i)).toBeInTheDocument();
    });
    expect(probeCalls).toBe(2);
    expect(prepareCalls).toBe(1);
    localStorage.removeItem('token');
  });

  it('shows a safe message on planner prep failure and ignores a ready payload when res is not ok', async () => {
    localStorage.setItem('token', 'test-token');
    let prepareCalls = 0;
    let attempt = 0;
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: {
            data: {
              model_status: 'available',
              runtime_status: 'running',
              planner_status: 'cold',
            },
          },
        }),
      },
      {
        match: '/api/onboarding/prepare-ollama-planner',
        res: () => {
          prepareCalls += 1;
          attempt += 1;
          if (attempt === 1) {
            return {
              ok: false,
              status: 503,
              json: { data: { planner_status: 'ready' } },
            };
          }
          throw new Error('socket hang up');
        },
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
      ).toBeInTheDocument();
    });

    fireEvent.click(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    );
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/could not be prepared/i);
    });
    expect(screen.queryByText(/Qwen2\.5 Coder 14B is loaded for spreadsheet planning/i)).not.toBeInTheDocument();

    fireEvent.click(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    );
    await waitFor(() => {
      expect(prepareCalls).toBe(2);
      expect(
        screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
      ).toBeEnabled();
    });
    expect(screen.getByRole('alert')).toHaveTextContent(/could not be prepared/i);
    expect(screen.queryByText(/socket hang up/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Qwen2\.5 Coder 14B is loaded for spreadsheet planning/i)).not.toBeInTheDocument();
    localStorage.removeItem('token');
  });

  it('lets the user continue without a model after local planner preparation fails', async () => {
    localStorage.setItem('token', 'test-token');
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: {
            data: {
              model_status: 'available',
              runtime_status: 'idle',
              planner_status: 'cold',
            },
          },
        }),
      },
      {
        match: '/api/onboarding/prepare-ollama-planner',
        res: () => ({
          ok: false,
          status: 503,
          json: { data: { planner_status: 'cold' } },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    await screen.findByRole('button', { name: /Prepare spreadsheet planner/i });
    fireEvent.click(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    );

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/could not be prepared/i);
    // Retry remains available.
    expect(
      screen.getByRole('button', { name: /Prepare spreadsheet planner/i })
    ).toBeEnabled();

    const providerLink = within(alert).getByRole('link', {
      name: /Use an approved API provider/i,
    });
    expect(providerLink).toHaveAttribute('href', '#api-provider');
    const providerSection = document.getElementById('api-provider') as HTMLElement;
    expect(providerSection).toHaveTextContent('Enter an API key');
    expect(providerSection).toHaveTextContent(/approved for your data/i);
    expect(providerSection).toHaveTextContent(/usage may incur provider costs/i);
    fireEvent.click(providerLink);
    expect(providerSection).toHaveFocus();

    const modelFree = within(alert).getByRole('button', {
      name: /Continue without a model/i,
    });
    fireEvent.click(modelFree);

    expect(
      screen.getByRole('heading', { name: /Workspace ready/i })
    ).toBeInTheDocument();
    expect(screen.getByText(/No AI provider is saved/i)).toBeInTheDocument();
    expect(screen.getByText('make sample')).toBeInTheDocument();
    expect(screen.queryByText(/qualified/i)).not.toBeInTheDocument();

    const calls = (global.fetch as jest.Mock).mock.calls.map(([url]) =>
      String(url)
    );
    expect(
      calls.filter((url) => url.includes('/prepare-ollama-planner'))
    ).toHaveLength(1);
    expect(calls.some((url) => url.includes('/keys'))).toBe(false);
    expect(calls.some((url) => url.includes('/test'))).toBe(false);
    expect(calls.some((url) => url.includes('/starter-check'))).toBe(false);
    expect(calls.some((url) => url.includes('/api/onboarding/update'))).toBe(false);
    expect(mockOnUpdate).not.toHaveBeenCalled();
    expect(mockCreateBrowserSample).not.toHaveBeenCalled();
    localStorage.removeItem('token');
  });

  it('leaves the existing UI unchanged for older responses without runtime_status', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: true, json: { data: { reachable: true } } }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(await screen.findByText('Detected')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Enable Ollama/i })
    ).toBeInTheDocument();
    expect(screen.queryByText(/No chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/A chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Prepare a local model')).not.toBeInTheDocument();
  });

  it('does not show cold start hints when runtime_status is unknown', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: {
            data: { model_status: 'available', runtime_status: 'unknown' },
          },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: /Enable Ollama/i })
      ).toBeInTheDocument();
    });
    expect(screen.queryByText(/No chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/A chat model is loaded/i)).not.toBeInTheDocument();
    expect(screen.queryByText('Prepare a local model')).not.toBeInTheDocument();
  });

  it('enables Ollama, toasts success, updates the user and advances to Ready', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: true, json: { data: { reachable: true } } }),
      },
      { match: '/api/ai/providers/ollama/keys', res: () => ({ ok: true, json: {} }) },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    fireEvent.click(await screen.findByRole('button', { name: /Enable Ollama/i }));
    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Ollama connected', variant: 'success' })
      );
    });
    expect(mockOnUpdate).toHaveBeenCalledWith({
      onboarding_completed: false,
      provider_configured: 'ollama',
    });
    expect(screen.getByRole('heading', { name: /Workspace ready/i })).toBeInTheDocument();

    const post = (global.fetch as jest.Mock).mock.calls.find(
      ([url]: [string, RequestInit?]) => String(url).includes('/api/ai/providers/ollama/keys')
    );
    expect(post).toBeDefined();
    // F4: canonical lookup identity + separate display label — the wizard
    // must post exactly what Settings→AI posts ("default"), or the stored
    // key is invisible to every resolver until a Settings re-save.
    expect(JSON.parse(post[1].body)).toEqual(expect.objectContaining({
      api_key: 'ollama-local-no-key-required',
      key_name: 'default',
      label: 'Ollama (local)',
      environment: 'production',
    }));
  });

  it('shows install instructions when Ollama is not reachable', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: true, json: { data: { reachable: false, install_url: 'https://ollama.test/dl' } } }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText('Ollama not detected on this machine.')
    ).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /Install Ollama/i });
    expect(link).toHaveAttribute('href', 'https://ollama.test/dl');
  });

  it('shows install guidance and a retry when Ollama is unavailable', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: {
            data: {
              reachable: false,
              model_status: 'unavailable',
              install_url: 'https://ollama.test/dl',
            },
          },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText('Ollama not detected on this machine.')
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Install Ollama/i })).toHaveAttribute(
      'href',
      'https://ollama.test/dl'
    );
    expect(screen.getByRole('button', { name: /Check again/i })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Enable Ollama/i })
    ).not.toBeInTheDocument();

    const probeCall = (global.fetch as jest.Mock).mock.calls.find(([url]) =>
      String(url).includes('/api/onboarding/probe-ollama')
    );
    expect(probeCall[0]).toContain('include_models=true');
  });

  it('asks for a compatible model when Ollama has no models', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: { data: { reachable: true, model_status: 'empty' } },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText(/no chat model was found/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/embedding models cannot answer questions/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Check again/i })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Enable Ollama/i })
    ).not.toBeInTheDocument();
  });

  it('suggests checking model storage when Ollama models cannot be read', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({
          ok: true,
          json: { data: { reachable: true, model_status: 'unreadable' } },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText(/could not list its models/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/check model storage or restart ollama/i)).toBeInTheDocument();
    expect(
      screen.getByText(/reconnect external model storage if applicable/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/continue without a model using the bundled sample/i)
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Check again/i })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Enable Ollama/i })
    ).not.toBeInTheDocument();
  });

  it('reprobes Ollama after Back and Next instead of keeping a stale enable action', async () => {
    let probeCalls = 0;
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => {
          probeCalls += 1;
          return probeCalls === 1
            ? {
                ok: true,
                json: { data: { reachable: true, model_status: 'available' } },
              }
            : {
                ok: true,
                json: { data: { reachable: true, model_status: 'unreadable' } },
              };
        },
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByRole('button', { name: /Enable Ollama/i })
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /^Back$/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText(/could not list its models/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Enable Ollama/i })
    ).not.toBeInTheDocument();
    expect(probeCalls).toBe(2);
  });

  it('clears an unreadable Ollama result when the wizard closes and reprobes on reopen', async () => {
    let probeCalls = 0;
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => {
          probeCalls += 1;
          return probeCalls === 1
            ? {
                ok: true,
                json: { data: { reachable: true, model_status: 'unreadable' } },
              }
            : {
                ok: true,
                json: { data: { reachable: true, model_status: 'available' } },
              };
        },
      },
    ]);
    const props = {
      onClose: mockOnClose,
      user: { first_name: 'Ada' },
      onUpdate: mockOnUpdate,
    };
    const { rerender } = render(<OnboardingWizard isOpen {...props} />);
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText(/could not list its models/i)
    ).toBeInTheDocument();

    rerender(<OnboardingWizard isOpen={false} {...props} />);
    rerender(<OnboardingWizard isOpen {...props} />);

    expect(
      await screen.findByRole('button', { name: /Enable Ollama/i })
    ).toBeInTheDocument();
    expect(probeCalls).toBe(2);
  });

  it('ignores a delayed Ollama probe from before the user left Connect', async () => {
    let resolveFirst: (() => void) | undefined;
    const firstResponse = new Promise<void>((resolve) => {
      resolveFirst = resolve;
    });
    let probeCalls = 0;

    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes('/api/onboarding/probe-ollama')) {
        probeCalls += 1;
        if (probeCalls === 1) {
          return firstResponse.then(() => ({
            ok: true,
            status: 200,
            json: async () => ({
              data: { reachable: true, model_status: 'available' },
            }),
          }));
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            data: { reachable: true, model_status: 'unreadable' },
          }),
        });
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    });

    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    fireEvent.click(screen.getByRole('button', { name: /^Back$/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText(/could not list its models/i)
    ).toBeInTheDocument();

    resolveFirst?.();
    // Let the delayed response and its stale-result guard run before asserting.
    await Promise.resolve();
    await Promise.resolve();
    await waitFor(() => {
      expect(
        screen.queryByRole('button', { name: /Enable Ollama/i })
      ).not.toBeInTheDocument();
    });
    expect(screen.getByText(/could not list its models/i)).toBeInTheDocument();
    expect(probeCalls).toBe(2);
  });

  it('retries after a transport failure and only enables on an explicit click', async () => {
    let probeCalls = 0;
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => {
          probeCalls += 1;
          if (probeCalls === 1) throw new Error('network down');
          return {
            ok: true,
            json: { data: { reachable: true, model_status: 'available' } },
          };
        },
      },
      { match: '/api/ai/providers/ollama/keys', res: () => ({ ok: true, json: {} }) },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(
      await screen.findByText('Ollama not detected on this machine.')
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Enable Ollama/i })
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Check again/i }));

    expect(await screen.findByText('Detected')).toBeInTheDocument();
    expect(probeCalls).toBe(2);
    const fetchMock = global.fetch as jest.Mock;
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/keys'))
    ).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /Enable Ollama/i }));
    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Ollama connected' })
      );
    });
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/ollama/keys'))
    ).toBe(true);
  });

  it('keeps the save-key button disabled until the key is at least 10 characters', () => {
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    const keyInput = screen.getByPlaceholderText('sk-...');
    fireEvent.change(keyInput, { target: { value: 'short' } });
    expect(screen.getByRole('button', { name: /Save key & continue/i })).toBeDisabled();

    fireEvent.change(keyInput, { target: { value: 'sk-1234567890' } });
    expect(screen.getByRole('button', { name: /Save key & continue/i })).toBeEnabled();
  });

  test('shows the OpenCode Go note from dynamically loaded providers and swaps notes', async () => {
    mockFetch([
      { match: '/api/onboarding/probe-ollama', res: () => ({ ok: false, status: 200 }) },
      { match: '/api/ai/providers', res: () => ({ ok: true, json: { success: true, data: {
        providers: [['opencode-go', 'OpenCode Go'], ['opencode', 'OpenCode'], ['openai', 'OpenAI']].map(([id, name]) => ({
          provider: { id, name, description: '', base_url: null, supported_tasks: ['coding'], model: 'default' },
          has_api_keys: false, status: 'inactive', usage: {},
        })),
        total_providers: 3,
      } } }) },
    ]);

    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    await waitFor(() => expect(screen.getByRole('combobox')).toHaveTextContent(/OpenCode Go/i));
    const combobox = screen.getByRole('combobox');

    fireEvent.change(combobox, { target: { value: 'opencode-go' } });
    expect(await screen.findByText(/Go is designed for coding agents/i)).toBeInTheDocument();
    expect(screen.queryByText(/billed separately from Go/i)).not.toBeInTheDocument();

    fireEvent.change(combobox, { target: { value: 'opencode' } });
    expect(await screen.findByText(/billed separately from Go/i)).toBeInTheDocument();
    expect(screen.queryByText(/Go is designed for coding agents/i)).not.toBeInTheDocument();

    fireEvent.change(combobox, { target: { value: 'openai' } });
    expect(screen.queryByText(/Go is designed for coding agents/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/billed separately from Go/i)).not.toBeInTheDocument();
  });

  it('saves a valid API key for the selected provider and advances to Ready', async () => {
    mockFetch([
      { match: '/api/ai/providers/anthropic/keys', res: () => ({ ok: true, json: {} }) },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'anthropic' } });
    fireEvent.change(screen.getByPlaceholderText('sk-ant-...'), {
      target: { value: 'sk-ant-1234567890' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save key & continue/i }));

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'API key saved' })
      );
    });
    expect(mockOnUpdate).toHaveBeenCalledWith({
      onboarding_completed: false,
      provider_configured: 'anthropic',
    });
    expect(screen.getByRole('heading', { name: /Workspace ready/i })).toBeInTheDocument();

    const post = (global.fetch as jest.Mock).mock.calls.find(
      ([url]: [string, RequestInit?]) => String(url).includes('/api/ai/providers/anthropic/keys')
    );
    expect(post).toBeDefined();
    // F4: same canonical identity + label split as the Ollama card.
    expect(JSON.parse(post[1].body)).toEqual(expect.objectContaining({
      api_key: 'sk-ant-1234567890',
      key_name: 'default',
      label: 'anthropic (onboarding)',
      environment: 'production',
    }));
  });

  it('toasts an error when saving the API key fails', async () => {
    mockFetch([
      {
        match: '/api/ai/providers/openai/keys',
        res: () => ({ ok: false, status: 500, json: { detail: 'backend exploded' } }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    fireEvent.change(screen.getByPlaceholderText('sk-...'), {
      target: { value: 'sk-1234567890' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save key & continue/i }));

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Failed to save key', variant: 'error' })
      );
    });
    // Still on the Connect step — no advance.
    expect(screen.getByText('Connect Your Intelligence')).toBeInTheDocument();
  });

  it.each([['ollama'], [''], [null], [42]])(
    'rejects a mismatched catalogue provider value %p',
    async (provider) => {
      mockFetch([
        { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
        {
          match: '/api/ai/providers/openai/test',
          res: () => ({
            ok: true,
            json: {
              success: true,
              data: {
                ok: true,
                status: 'ok',
                message: 'ok',
                provider,
                model: 'gpt-4o-mini',
                sample_models: ['foreign-model'],
              },
            },
          }),
        },
      ]);

      await goToReadyWithApiKey();

      fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

      expect(await screen.findByText('Unexpected provider response')).toBeInTheDocument();
      expect(screen.queryByLabelText(/model for the sample check/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/foreign-model/)).not.toBeInTheDocument();

      const fetchMock = global.fetch as jest.Mock;
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).includes('/starter-check'))
      ).toBe(false);
    }
  );

  it('checks the saved provider only when asked and confirms a nonempty catalogue', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              message: 'ok',
              model: 'gpt-4o-mini',
              sample_models: ['gpt-4o-mini', 'gpt-4o'],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();

    const fetchMock = global.fetch as jest.Mock;
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/test'))).toBe(false);
    expect(screen.getByText(/Saving stores the provider/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(await screen.findByText('Model catalogue available')).toBeInTheDocument();
    expect(screen.getByText(/Catalogue sample includes/)).toHaveTextContent(/gpt-4o-mini/);
    expect(screen.getByText(/does not measure task quality/i)).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /Read the first-use guide/i })
    ).toHaveAttribute('href', 'https://github.com/rush86999/atom#try-atom-locally');

    const checkCall = fetchMock.mock.calls.find(([url]) =>
      String(url).includes('/api/ai/providers/openai/test')
    );
    expect(checkCall[1].method).toBe('POST');
    expect(checkCall[1].body).toBeUndefined();
    expect(checkCall[1].headers).toEqual({
      Authorization: 'Bearer onboarding-test-token',
    });
  });

  it('asks for a manual sample when the provider leaves the configured model unconfirmed', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              message: 'ok',
              model: 'gpt-5',
              model_count: 1,
              configured_model_available: null,
              sample_models: ['gpt-4o-mini'],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(
      await screen.findByText(/provider did not confirm your configured model/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByText('Configured model not available')
    ).not.toBeInTheDocument();

    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(modelSelect.value).toBe('');

    const run = screen.getByRole('button', { name: /Run one sample check/i });
    expect(run).toBeDisabled();

    const fetchMock = global.fetch as jest.Mock;
    const starterCalls = () =>
      fetchMock.mock.calls.filter(([url]) =>
        String(url).includes('/starter-check')
      );
    expect(starterCalls()).toHaveLength(0);

    fireEvent.change(modelSelect, { target: { value: 'gpt-4o-mini' } });
    expect(run).toBeEnabled();
    expect(starterCalls()).toHaveLength(0);
  });

  it('flags an unavailable configured model and links to Settings → AI', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              message: 'ok',
              model: 'gpt-5',
              model_count: 1,
              configured_model_available: false,
              sample_models: ['gpt-4o-mini'],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(await screen.findByText('Configured model not available')).toBeInTheDocument();
    expect(screen.getByText(/gpt-5/)).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /Open Settings → AI/i })
    ).toHaveAttribute('href', '/settings/ai');

    // No alternative is preselected: the sample starts empty and Run stays
    // disabled until the user explicitly picks a model.
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(modelSelect.value).toBe('');
    const placeholder = modelSelect.querySelector(
      'option[value=""]'
    ) as HTMLOptionElement;
    expect(placeholder).toHaveTextContent('Choose a model to test');
    expect(placeholder).toBeDisabled();

    const run = screen.getByRole('button', { name: /Run one sample check/i });
    expect(run).toBeDisabled();

    const fetchMock = global.fetch as jest.Mock;
    const starterCalls = () =>
      fetchMock.mock.calls.filter(([url]) =>
        String(url).includes('/starter-check')
      );
    expect(starterCalls()).toHaveLength(0);

    fireEvent.change(modelSelect, { target: { value: 'gpt-4o-mini' } });
    expect(run).toBeEnabled();
    expect(starterCalls()).toHaveLength(0);
  });

  it('offers a confirmed configured model even when the catalogue sample omits it', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'gpt-5',
              model_count: 2,
              configured_model_available: true,
              sample_models: ['gpt-4o-mini'],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(await screen.findByText('Model catalogue available')).toBeInTheDocument();
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['gpt-4o-mini', 'gpt-5']);
    expect(modelSelect.value).toBe('gpt-5');
  });

  it('does not offer an ineligible configured model and requires choosing an eligible one', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'text-embedding-3-small',
              model_count: 2,
              configured_model_available: true,
              configured_model_sample_eligible: false,
              sample_models: ['text-embedding-3-small', 'gpt-4o-mini'],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(await screen.findByText('Model catalogue available')).toBeInTheDocument();
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    const values = Array.from(modelSelect.querySelectorAll('option')).map(
      (option) => option.value
    );
    expect(values).toContain('gpt-4o-mini');
    expect(values).not.toContain('text-embedding-3-small');
    expect(modelSelect.value).toBe('');
    expect(
      screen.getByRole('button', { name: /Run one sample check/i })
    ).toBeDisabled();
  });

  it('asks for a structured text chat model when no eligible sample model exists', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'text-embedding-3-small',
              model_count: 1,
              configured_model_available: true,
              configured_model_sample_eligible: false,
              sample_models: ['text-embedding-3-small'],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(
      await screen.findByText('No model available for the sample')
    ).toBeInTheDocument();
    expect(
      screen.getByText(/chat model that supports structured text/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText(/model for the sample check/i)
    ).not.toBeInTheDocument();
  });

  it('keeps the user moving when the provider catalogue is empty', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              message: 'No models installed',
              sample_models: [],
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(await screen.findByText('No models in catalogue')).toBeInTheDocument();
    expect(screen.getByText(/pull a model/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Start Automating/i })).toBeEnabled();
  });

  it('asks for a specific model when the catalogue sample is empty but models are reported', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              message: 'Models available',
              model_count: 7,
              sample_models: [],
              configured_model_available: null,
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(await screen.findByText('No model available for the sample')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Run one sample check/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Start Automating/i })).toBeEnabled();
  });

  it('offers a model selector and runs one sample check only after an explicit click', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              message: 'ok',
              sample_models: ['gpt-4o-mini', 'gpt-4o'],
            },
          },
        }),
      },
      {
        match: '/api/ai/providers/openai/starter-check',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              status: 'passed',
              passed: true,
              provider: 'openai',
              model: 'gpt-4o',
            },
            message: 'ok',
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();

    const fetchMock = global.fetch as jest.Mock;
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes('/starter-check'))
    ).toBe(false);
    expect(screen.getByText(/one synthetic request/i)).toBeInTheDocument();
    expect(screen.getByText(/may incur provider usage/i)).toBeInTheDocument();
    expect(screen.getByText(/needs no user data/i)).toBeInTheDocument();
    // A normally available configured model still gets the default-model
    // disclaimer, and it is rendered only once.
    expect(
      screen.getAllByText(/Testing another model here does not change your default/i)
    ).toHaveLength(1);

    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['gpt-4o-mini', 'gpt-4o']);

    fireEvent.change(modelSelect, { target: { value: 'gpt-4o' } });
    fireEvent.click(screen.getByRole('button', { name: /Run one sample check/i }));

    expect(await screen.findByText('Sample passed')).toBeInTheDocument();
    expect(screen.getByText(/does not qualify a task/i)).toBeInTheDocument();
    expect(screen.getByText(/review each fact against its source/i)).toBeInTheDocument();
    expect(
      screen.getByText(/correct one fact, then try a new request/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/expect the model to ask rather than guess/i)
    ).toBeInTheDocument();

    const details = screen
      .getByText("Try a task before delegating")
      .closest("details");
    expect(details).not.toHaveAttribute("open");

    const fetchCallsBefore = fetchMock.mock.calls.length;
    fireEvent.click(screen.getByText("Try a task before delegating"));
    expect(details).toHaveAttribute("open");

    const practiceTask = screen.getByLabelText("Practice task") as HTMLSelectElement;
    expect(practiceTask.tagName).toBe("SELECT");
    expect(practiceTask.value).toBe("");
    expect(
      screen.getByRole("option", { name: "Choose a practice task" })
    ).toBeInTheDocument();
    const prepareQuote = screen.getByRole("option", {
      name: "Prepare a quote",
    }) as HTMLOptionElement;
    const planSeating = screen.getByRole("option", {
      name: "Plan seating",
    }) as HTMLOptionElement;

    expect(screen.queryByText(/invented 30-day expiry/i)).not.toBeInTheDocument();
    fireEvent.change(practiceTask, { target: { value: prepareQuote.value } });
    expect(practiceTask.value).toBe(prepareQuote.value);

    expect(screen.getByText(/invented 30-day expiry/i)).toBeInTheDocument();
    expect(screen.getByText(/Total CAD 47/)).toBeInTheDocument();
    expect(screen.getByText(/New total CAD 50/)).toBeInTheDocument();

    fireEvent.change(practiceTask, { target: { value: planSeating.value } });
    expect(practiceTask.value).toBe(planSeating.value);

    expect(screen.getByText(/4 tables/i)).toBeInTheDocument();
    expect(screen.getByText(/5 tables/i)).toBeInTheDocument();
    expect(
      screen.getByText(/ask how many seats per table/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/invented 30-day expiry/i)).not.toBeInTheDocument();

    expect(fetchMock.mock.calls).toHaveLength(fetchCallsBefore);

    const call = fetchMock.mock.calls.find(([url]) =>
      String(url).includes('/api/ai/providers/openai/starter-check')
    );
    expect(call).toBeDefined();
    expect(call[1].method).toBe('POST');
    expect(JSON.parse(call[1].body)).toEqual({
      model_id: 'gpt-4o',
      confirm: true,
    });
    expect(call[1].headers).toEqual({
      'Content-Type': 'application/json',
      Authorization: 'Bearer onboarding-test-token',
    });
  });

  it('preselects a sixth starter suggestion without inference and clears the note on override', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: null,
              sample_models: ['m1', 'm2', 'm3', 'm4', 'm5'],
              starter_suggestion: 'm6',
            },
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();

    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['m1', 'm2', 'm3', 'm4', 'm5', 'm6']);
    expect(modelSelect.value).toBe('m6');
    const note = screen.getByText(
      /Suggested for planning based on model scores/i
    );
    expect(note).toHaveTextContent(
      'Suggested for planning based on model scores. Run the sample, then review a practice task before using real data.'
    );
    const starterCalls = () =>
      (global.fetch as jest.Mock).mock.calls.filter(([url]) =>
        String(url).includes('/starter-check')
      );
    expect(starterCalls()).toHaveLength(0);

    fireEvent.change(modelSelect, { target: { value: 'm2' } });
    expect(modelSelect.value).toBe('m2');
    expect(
      screen.queryByText(/Suggested for planning based on model scores/i)
    ).not.toBeInTheDocument();
    expect(starterCalls()).toHaveLength(0);
  });

  it('keeps valid options but requires a manual choice when starter selection is required', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: null,
              sample_models: ['m1', 'm2', 'm3'],
              starter_suggestion: 'm4',
              starter_selection_required: true,
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(
      await screen.findByText(/No model is recommended for this provider/i)
    ).toHaveTextContent(
      'No model is recommended for this provider. Choose a model manually, then run the sample.'
    );
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['', 'm1', 'm2', 'm3']);
    expect(modelSelect.value).toBe('');
    expect(
      screen.queryByText(/Suggested for planning based on model scores/i)
    ).not.toBeInTheDocument();

    const run = screen.getByRole('button', { name: /Run one sample check/i });
    expect(run).toBeDisabled();
    const starterCalls = () =>
      (global.fetch as jest.Mock).mock.calls.filter(([url]) =>
        String(url).includes('/starter-check')
      );
    expect(starterCalls()).toHaveLength(0);

    fireEvent.change(modelSelect, { target: { value: 'm2' } });
    expect(modelSelect.value).toBe('m2');
    expect(run).toBeEnabled();
    expect(
      screen.queryByText(/No model is recommended for this provider/i)
    ).not.toBeInTheDocument();
    expect(starterCalls()).toHaveLength(0);
  });

  it('keeps a confirmed configured model ahead of required manual starter selection', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'gpt-5',
              model_count: 3,
              configured_model_available: true,
              sample_models: ['m1', 'm2'],
              starter_selection_required: true,
            },
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['m1', 'm2', 'gpt-5']);
    expect(modelSelect.value).toBe('gpt-5');
    expect(
      screen.queryByText(/No model is recommended for this provider/i)
    ).not.toBeInTheDocument();
  });

  it('keeps a confirmed configured model ahead of a backend starter suggestion', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'gpt-5',
              model_count: 6,
              configured_model_available: true,
              sample_models: ['m1', 'm2', 'm3', 'm4', 'm5'],
              starter_suggestion: 'm6',
            },
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();

    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    const values = Array.from(modelSelect.querySelectorAll('option')).map(
      (o) => o.value
    );
    expect(values).toEqual(['m1', 'm2', 'm3', 'm4', 'm5', 'gpt-5']);
    expect(values).not.toContain('m6');
    expect(modelSelect.value).toBe('gpt-5');
    expect(
      screen.queryByText(/Suggested for planning based on model scores/i)
    ).not.toBeInTheDocument();
    expect(
      (global.fetch as jest.Mock).mock.calls.some(([url]) =>
        String(url).includes('/starter-check')
      )
    ).toBe(false);
  });

  it('honors a better starter suggestion for an auto-installed bundled model when the default is absent', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'bundled-default',
              model_count: 3,
              configured_model_available: false,
              configured_model_sample_eligible: false,
              sample_models: ['m1', 'm2', 'm3'],
              starter_suggestion: 'm2',
              starter_bundled_model: true,
            },
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();

    expect(
      screen.queryByText('Configured model not available')
    ).not.toBeInTheDocument();
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['m1', 'm2', 'm3']);
    expect(modelSelect.value).toBe('m2');
    expect(
      screen.getByText(/Suggested for planning based on model scores/i)
    ).toBeInTheDocument();
    expect(
      (global.fetch as jest.Mock).mock.calls.some(([url]) =>
        String(url).includes('/starter-check')
      )
    ).toBe(false);
  });

  it('ignores bundled model availability and does not add the default when starter_bundled_model is true', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'bundled-default',
              model_count: 3,
              configured_model_available: true,
              configured_model_sample_eligible: true,
              sample_models: ['m1', 'm2', 'm3'],
              starter_suggestion: 'm3',
              starter_bundled_model: true,
            },
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();

    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    const values = Array.from(
      modelSelect.querySelectorAll('option')
    ).map((o) => o.value);
    expect(values).toEqual(['m1', 'm2', 'm3']);
    expect(values).not.toContain('bundled-default');
    expect(modelSelect.value).toBe('m3');
    expect(
      screen.getByText(/Suggested for planning based on model scores/i)
    ).toBeInTheDocument();
  });

  it('requires manual choice for an auto-installed bundled model when starter selection is required', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: 'bundled-default',
              model_count: 3,
              configured_model_available: true,
              sample_models: ['m1', 'm2', 'm3'],
              starter_suggestion: 'm4',
              starter_bundled_model: true,
              starter_selection_required: true,
            },
          },
        }),
      },
    ]);

    await goToReadyWithApiKey();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

    expect(
      await screen.findByText(/No model is recommended for this provider/i)
    ).toHaveTextContent(
      'No model is recommended for this provider. Choose a model manually, then run the sample.'
    );
    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(
      Array.from(modelSelect.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(['', 'm1', 'm2', 'm3']);
    expect(modelSelect.value).toBe('');
    expect(
      screen.queryByText(/Suggested for planning based on model scores/i)
    ).not.toBeInTheDocument();

    const run = screen.getByRole('button', { name: /Run one sample check/i });
    expect(run).toBeDisabled();
    const starterCalls = () =>
      (global.fetch as jest.Mock).mock.calls.filter(([url]) =>
        String(url).includes('/starter-check')
      );
    expect(starterCalls()).toHaveLength(0);

    fireEvent.change(modelSelect, { target: { value: 'm2' } });
    expect(modelSelect.value).toBe('m2');
    expect(run).toBeEnabled();
    expect(
      screen.queryByText(/No model is recommended for this provider/i)
    ).not.toBeInTheDocument();
    expect(starterCalls()).toHaveLength(0);
  });

  it.each([
    ['missing', undefined],
    ['false', false],
    ['string true', 'true'],
    ['numeric one', 1],
    ['null', null],
  ])(
    'keeps configured-model handling conservative when starter_bundled_model is %s',
    async (_label, marker) => {
      const data: any = {
        ok: true,
        status: 'ok',
        model: 'gpt-5',
        model_count: 1,
        configured_model_available: false,
        sample_models: ['m1', 'm2'],
        starter_suggestion: 'm2',
      };
      if (marker !== undefined) {
        data.starter_bundled_model = marker;
      }

      mockFetch([
        { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
        {
          match: '/api/ai/providers/openai/test',
          res: () => ({
            ok: true,
            json: { success: true, data },
          }),
        },
      ]);

      await goToReadyWithApiKey();
      fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

      expect(
        await screen.findByText('Configured model not available')
      ).toBeInTheDocument();
      const modelSelect = screen.getByLabelText(
        /model for the sample check/i
      ) as HTMLSelectElement;
      expect(modelSelect.value).toBe('');
      expect(
        screen.queryByText(/Suggested for planning based on model scores/i)
      ).not.toBeInTheDocument();
      expect(
        screen.getByRole('button', { name: /Run one sample check/i })
      ).toBeDisabled();
    }
  );

  it('withholds a pass when the returned provider or model does not match', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: { ok: true, status: 'ok', sample_models: ['gpt-4o', 'gpt-4o-mini'] },
          },
        }),
      },
      {
        match: '/api/ai/providers/openai/starter-check',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              status: 'passed',
              passed: true,
              provider: 'openai',
              // The first catalogue model (the default selection) is gpt-4o.
              model: 'gpt-4o-mini',
            },
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();
    fireEvent.click(screen.getByRole('button', { name: /Run one sample check/i }));

    expect(await screen.findByText('Sample routed elsewhere')).toBeInTheDocument();
    expect(screen.queryByText('Sample passed')).not.toBeInTheDocument();
    expect(
      screen.queryByText('Try a task before delegating')
    ).not.toBeInTheDocument();
  });

  it.each([
    ['wrong_answer', /did not match the sample/i],
    ['route_mismatch', /did not come from the selected provider and model/i],
    ['unavailable', /selected model was unavailable for this request/i],
    ['refused', /declined the sample request/i],
    ['timeout', /The model did not answer in time\. If your local model is still loading, wait until it is ready and the earlier request has finished before retrying\. If the timeout persists, choose a different model or use the sample document\./],
    ['malformed_response', /Choose a different model/i],
  ])(
    'shows generic recovery for a %s result without echoing backend text',
    async (status, copy) => {
      mockFetch([
        { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
        {
          match: '/api/ai/providers/openai/test',
          res: () => ({
            ok: true,
            json: {
              success: true,
              data: { ok: true, status: 'ok', sample_models: ['gpt-4o-mini'] },
            },
          }),
        },
        {
          match: '/api/ai/providers/openai/starter-check',
          res: () => ({
            ok: true,
            json: {
              success: false,
              data: { status, passed: false, provider: null, model: null },
              message: 'RAW BACKEND DETAIL',
            },
          }),
        },
      ]);

      await goToReadyWithCatalogue();
      fireEvent.click(screen.getByRole('button', { name: /Run one sample check/i }));

      expect(await screen.findByText(copy)).toBeInTheDocument();
      expect(screen.queryByText(/RAW BACKEND DETAIL/)).not.toBeInTheDocument();
      expect(screen.queryByText('Sample passed')).not.toBeInTheDocument();
    }
  );

  it('offers the ranked alternate after the suggested model is wrong and selects it without running or saving', async () => {
    mockFetch([
      { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
      {
        match: '/api/ai/providers/openai/test',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              ok: true,
              status: 'ok',
              model: null,
              sample_models: ['gpt-4o-mini', 'gpt-4o'],
              starter_suggestion: 'gpt-4o-mini',
              starter_alternative: 'gpt-4o',
            },
          },
        }),
      },
      {
        match: '/api/ai/providers/openai/starter-check',
        res: () => ({
          ok: true,
          json: {
            success: false,
            data: {
              status: 'wrong_answer',
              passed: false,
              provider: 'openai',
              model: 'gpt-4o-mini',
            },
            message: 'RAW BACKEND DETAIL',
          },
        }),
      },
    ]);

    await goToReadyWithCatalogue();

    const modelSelect = screen.getByLabelText(
      /model for the sample check/i
    ) as HTMLSelectElement;
    expect(modelSelect.value).toBe('gpt-4o-mini');
    const fetchMock = global.fetch as jest.Mock;
    const starterCalls = () =>
      fetchMock.mock.calls.filter(([url]) =>
        String(url).includes('/starter-check')
      );
    expect(starterCalls()).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: /Run one sample check/i }));

    expect(await screen.findByText(/did not match the sample/i)).toBeInTheDocument();
    expect(screen.queryByText(/RAW BACKEND DETAIL/)).not.toBeInTheDocument();
    const selectAlternate = await screen.findByRole('button', {
      name: 'Select gpt-4o for the next sample',
    });
    expect(selectAlternate).toHaveAttribute('type', 'button');
    expect(
      screen.getByText(/same provider, ranked for planning/i)
    ).toBeInTheDocument();
    expect(
      screen.getByText(/click Run one sample check to try it/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/Choose another model above, or review/i)
    ).not.toBeInTheDocument();
    expect(starterCalls()).toHaveLength(1);

    const callsBeforeSelect = fetchMock.mock.calls.length;
    const updatesBeforeSelect = mockOnUpdate.mock.calls.length;

    fireEvent.click(selectAlternate);

    expect(modelSelect.value).toBe('gpt-4o');
    expect(screen.queryByText(/did not match the sample/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', {
        name: /Select gpt-4o for the next sample/i,
      })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(/same provider, ranked for planning/i)
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Run one sample check/i })
    ).toBeEnabled();
    // Selecting the alternate only changes the model selection.
    expect(fetchMock.mock.calls).toHaveLength(callsBeforeSelect);
    expect(starterCalls()).toHaveLength(1);
    expect(mockOnUpdate.mock.calls).toHaveLength(updatesBeforeSelect);
    expect(
      fetchMock.mock.calls.some(([url]) =>
        String(url).includes('/api/onboarding/update')
      )
    ).toBe(false);
  });

  it('offers manual recovery after a failed local starter check without switching providers', async () => {
    await goToReadyWithOllama();
    fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));
    await screen.findByText('Model catalogue available');
    fireEvent.click(screen.getByRole('button', { name: /Run one sample check/i }));

    expect(await screen.findByText('Sample did not pass')).toBeInTheDocument();
    expect(screen.getByText(/choose another installed model/i)).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /Settings → AI/i })
    ).toHaveAttribute('href', '/settings/ai');
    expect(
      screen.getByText(/finish setup to use the bundled sample/i)
    ).toBeInTheDocument();

    // Recovery is user-driven only: no automatic key, catalogue, or sample retry.
    const calls = (global.fetch as jest.Mock).mock.calls.map(([url]) => String(url));
    expect(calls.filter((url) => url.includes('/ollama/keys'))).toHaveLength(1);
    expect(calls.filter((url) => url.includes('/ollama/test'))).toHaveLength(1);
    expect(calls.filter((url) => url.includes('/starter-check'))).toHaveLength(1);
  });

  it('disables the sample check in flight and prevents duplicate requests', async () => {
    let resolveStarter: (() => void) | undefined;
    const pending = new Promise<void>((resolve) => {
      resolveStarter = resolve;
    });

    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes('/api/ai/providers/openai/keys')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
      }
      if (String(url).includes('/api/ai/providers/openai/test')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            success: true,
            data: { ok: true, status: 'ok', sample_models: ['gpt-4o-mini'] },
          }),
        });
      }
      if (String(url).includes('/starter-check')) {
        return pending.then(() => ({
          ok: true,
          status: 200,
          json: async () => ({
            success: true,
            data: {
              status: 'passed',
              passed: true,
              provider: 'openai',
              model: 'gpt-4o-mini',
            },
          }),
        }));
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    });

    await goToReadyWithCatalogue();
    const run = screen.getByRole('button', { name: /Run one sample check/i });
    fireEvent.click(run);
    expect(run).toBeDisabled();
    fireEvent.click(run);

    resolveStarter?.();
    expect(await screen.findByText('Sample passed')).toBeInTheDocument();

    const calls = (global.fetch as jest.Mock).mock.calls.filter(([url]) =>
      String(url).includes('/starter-check')
    );
    expect(calls).toHaveLength(1);
  });

  it('ignores a sample result that lands after the user goes back', async () => {
    let resolveStarter: (() => void) | undefined;
    const pending = new Promise<void>((resolve) => {
      resolveStarter = resolve;
    });

    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes('/api/ai/providers/openai/keys')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
      }
      if (String(url).includes('/api/ai/providers/openai/test')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            success: true,
            data: { ok: true, status: 'ok', sample_models: ['gpt-4o-mini'] },
          }),
        });
      }
      if (String(url).includes('/starter-check')) {
        return pending.then(() => ({
          ok: true,
          status: 200,
          json: async () => ({
            success: true,
            data: {
              status: 'passed',
              passed: true,
              provider: 'openai',
              model: 'gpt-4o-mini',
            },
          }),
        }));
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    });

    await goToReadyWithCatalogue();
    fireEvent.click(screen.getByRole('button', { name: /Run one sample check/i }));
    fireEvent.click(screen.getByRole('button', { name: /^Back$/i }));
    resolveStarter?.();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(screen.getByRole('heading', { name: /Workspace ready/i })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByText('Sample passed')).not.toBeInTheDocument();
    });
    expect(
      screen.queryByRole('button', { name: /Run one sample check/i })
    ).not.toBeInTheDocument();
  });

  it.each([
    {
      label: 'authentication failure',
      status: 401,
      body: {
        success: false,
        data: { ok: false, status: 'authentication_failed', message: 'Invalid API key' },
      },
      title: 'Provider authentication failed',
      nextAction: /Re-enter a valid API key/i,
    },
    {
      label: 'quota or rate limit',
      status: 429,
      body: {
        success: false,
        data: { ok: false, status: 'usage_limit', message: 'Rate limit reached' },
      },
      title: 'Provider quota or rate limit reached',
      nextAction: /Review the provider plan/i,
    },
    {
      label: 'unavailable provider',
      status: 503,
      body: {
        success: false,
        data: { ok: false, status: 'unavailable', message: 'Connection refused' },
      },
      title: 'Provider unavailable',
      nextAction: /Confirm it is running/i,
    },
    {
      label: 'malformed response',
      status: 200,
      body: {
        success: true,
        data: { ok: true, status: 'ok', sample_models: 'not-an-array' },
      },
      title: 'Unexpected provider response',
      nextAction: /unexpected response/i,
    },
  ])(
    'explains $label and preserves continue without a model',
    async ({ status, body, title, nextAction }) => {
      mockFetch([
        { match: '/api/ai/providers/openai/keys', res: () => ({ ok: true, json: {} }) },
        { match: '/api/ai/providers/openai/test', res: () => ({ ok: status < 400, status, json: body }) },
      ]);

      await goToReadyWithApiKey();
      fireEvent.click(screen.getByRole('button', { name: /Check provider/i }));

      expect(await screen.findByText(title)).toBeInTheDocument();
      expect(screen.getByText(nextAction)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Start Automating/i })).toBeEnabled();
    }
  );

  it('does not show provider check or call the test endpoint when skipping Connect', () => {
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    expect(screen.getByText('Connect Your Intelligence')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    expect(screen.getByRole('heading', { name: /Workspace ready/i })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Check provider/i })).not.toBeInTheDocument();
    expect(screen.getByText(/No AI provider is saved/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Run one sample check/i })).not.toBeInTheDocument();
    expect(
      (global.fetch as jest.Mock).mock.calls.some(([url]) =>
        String(url).includes('/test') || String(url).includes('/starter-check')
      )
    ).toBe(false);
  });

  it('completes onboarding, calls onUpdate and closes the dialog', async () => {
    mockFetch([
      { match: '/api/onboarding/update', res: () => ({ ok: true, json: {} }) },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    expect(screen.getByRole('heading', { name: /Workspace ready/i })).toBeInTheDocument();
    expect(screen.getByText(/does not run or send anything/i)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Start Automating' })
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Start Automating' }));

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: "You're all set!" })
      );
    });
    expect(mockOnUpdate).toHaveBeenCalledWith({ onboarding_completed: true });
    expect(mockOnClose).toHaveBeenCalledTimes(1);
    expect(mockPush).not.toHaveBeenCalled();

    const post = (global.fetch as jest.Mock).mock.calls.find(
      ([url]: [string, RequestInit?]) => String(url).includes('/api/onboarding/update')
    );
    expect(JSON.parse(post[1].body)).toEqual({ completed: true, step: 'completed' });
  });

  it('surfaces a failure when the onboarding update is rejected', async () => {
    mockFetch([
      { match: '/api/onboarding/update', res: () => ({ ok: false, status: 401, json: {} }) },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Start Automating/i }));

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Could not complete onboarding', variant: 'destructive' })
      );
    });
    expect(mockOnClose).not.toHaveBeenCalled();
    expect(mockOnUpdate).not.toHaveBeenCalledWith({ onboarding_completed: true });
  });

  it('populates the provider dropdown from the live registry and excludes Ollama', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: true, json: { data: { reachable: false } } }),
      },
      {
        // Tenant-scoped BYOK registry, wrapped in the ApiResponse envelope.
        match: '/api/ai/providers',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              providers: [
                { provider: { id: 'openai', name: 'OpenAI' }, has_api_keys: true, status: 'active' },
                { provider: { id: 'openrouter', name: 'OpenRouter' }, has_api_keys: false, status: 'inactive' },
                { provider: { id: 'moonshot', name: 'Moonshot AI (Kimi)' }, has_api_keys: false, status: 'inactive' },
                { provider: { id: 'ollama', name: 'Ollama' }, has_api_keys: false, status: 'inactive' },
              ],
              total_providers: 4,
            },
          },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    const select = await screen.findByRole('combobox');
    // The live registry fetch resolves after the seed list renders — wait for
    // the options to swap.
    await waitFor(() => {
      const options = Array.from(select.querySelectorAll('option')).map((o) => o.value);
      expect(options).toContain('openrouter');
      expect(options).toContain('moonshot');
    });
    const options = Array.from(select.querySelectorAll('option')).map((o) => o.value);
    expect(options).not.toContain('ollama'); // Card A owns the Ollama path
  });

  it('falls back to the seeded provider list when the registry fetch fails', async () => {
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: false, status: 200 }),
      },
      { match: '/api/ai/providers', res: () => ({ ok: false, status: 401, json: {} }) },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    const select = await screen.findByRole('combobox');
    const options = Array.from(select.querySelectorAll('option')).map((o) => o.value);
    expect(options).toEqual(
      expect.arrayContaining(['openai', 'openrouter', 'anthropic', 'deepseek', 'glm'])
    );
  });

  it('shows the selected configured model for any registry provider and updates it on switch', async () => {
    const LONG_MODEL =
      'provider/very-long-configured-model-identifier-that-must-wrap-on-mobile-screens';
    mockFetch([
      {
        match: '/api/onboarding/probe-ollama',
        res: () => ({ ok: true, json: { data: { reachable: false } } }),
      },
      {
        match: '/api/ai/providers',
        res: () => ({
          ok: true,
          json: {
            success: true,
            data: {
              providers: [
                {
                  provider: { id: 'openai', name: 'OpenAI', model: 'gpt-4o-mini' },
                  has_api_keys: true,
                  status: 'active',
                },
                {
                  provider: { id: 'deepseek', name: 'DeepSeek', model: 'deepseek-flash' },
                  has_api_keys: false,
                  status: 'inactive',
                },
                {
                  provider: { id: 'custom', name: 'Custom Provider', model: LONG_MODEL },
                  has_api_keys: false,
                  status: 'inactive',
                },
                {
                  provider: { id: 'ollama', name: 'Ollama', model: 'llama3' },
                  has_api_keys: false,
                  status: 'inactive',
                },
              ],
              total_providers: 4,
            },
          },
        }),
      },
    ]);
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    const select = await screen.findByRole('combobox', { name: /^provider$/i });
    expect(screen.getByLabelText(/^api key$/i)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('gpt-4o-mini')).toBeInTheDocument();
    });
    const fetchMock = global.fetch as jest.Mock;
    const callsBeforeSwitch = fetchMock.mock.calls.length;

    const modelNote = screen.getByTestId('onboarding-configured-model');
    expect(modelNote).toHaveTextContent(
      'Configured model: gpt-4o-mini Check availability after saving.'
    );
    expect(modelNote).not.toHaveTextContent(/\bready\b|\brouted\b|\bverified\b/i);

    fireEvent.change(select, { target: { value: 'deepseek' } });
    await waitFor(() => {
      expect(screen.getByText('deepseek-flash')).toBeInTheDocument();
    });
    expect(screen.queryByText('gpt-4o-mini')).not.toBeInTheDocument();
    expect(screen.getByTestId('onboarding-configured-model')).toHaveTextContent(
      'Check availability after saving.'
    );

    fireEvent.change(select, { target: { value: 'custom' } });
    const longModel = await screen.findByText(LONG_MODEL);
    expect(longModel.className).toContain('break-all');
    expect(longModel.parentElement?.className).toContain('break-words');
    expect(screen.queryByText('deepseek-flash')).not.toBeInTheDocument();

    // Switching providers only re-renders from the already-fetched registry.
    expect(fetchMock.mock.calls).toHaveLength(callsBeforeSwitch);
    expect(
      fetchMock.mock.calls.filter(([url]) =>
        String(url).includes('/api/ai/providers')
      )
    ).toHaveLength(1);
  });

  it.each([
    ['absent', '__OMIT__'],
    ['null', null],
    ['numeric', 42],
    ['object', { id: 'default' }],
    ['blank', '   '],
    ['default', 'default'],
    ['latest', 'latest'],
    ['router', 'router'],
    ['mixed-case default variant', 'Default-Model'],
    ['auto slash default', 'auto/default'],
    ['auto model variant', 'AUTO_MODEL'],
    ['punctuation only', '---'],
  ])(
    'hides an absent, invalid or placeholder configured model (%s)',
    async (_label, model) => {
      const hiddenProvider: any = { id: 'hidden', name: 'Hidden Provider' };
      if (model !== '__OMIT__') hiddenProvider.model = model;

      mockFetch([
        {
          match: '/api/onboarding/probe-ollama',
          res: () => ({ ok: true, json: { data: { reachable: false } } }),
        },
        {
          match: '/api/ai/providers',
          res: () => ({
            ok: true,
            json: {
              success: true,
              data: {
                providers: [
                  {
                    provider: { id: 'deepseek', name: 'DeepSeek', model: 'deepseek-flash' },
                    has_api_keys: false,
                    status: 'inactive',
                  },
                  { provider: hiddenProvider, has_api_keys: false, status: 'inactive' },
                ],
                total_providers: 2,
              },
            },
          }),
        },
      ]);
      renderWizard();
      fireEvent.click(screen.getByRole('button', { name: /Next/i }));
      fireEvent.click(screen.getByRole('button', { name: /Next/i }));

      const select = await screen.findByRole('combobox', { name: /^provider$/i });
      await waitFor(() => {
        expect(screen.getByText('deepseek-flash')).toBeInTheDocument();
        expect(
          Array.from(select.querySelectorAll('option')).map((o) => o.value)
        ).toContain('hidden');
      });

      fireEvent.change(select, { target: { value: 'hidden' } });
      await waitFor(() => {
        expect(screen.queryByText('deepseek-flash')).not.toBeInTheDocument();
      });
      expect(
        screen.queryByTestId('onboarding-configured-model')
      ).not.toBeInTheDocument();
      expect(
        screen.queryByText(/check availability after saving/i)
      ).not.toBeInTheDocument();
    }
  );

  it('keeps the offline seed fallback without a model display or extra requests', async () => {
    (global.fetch as jest.Mock) = jest.fn((url: string) => {
      if (String(url).includes('/api/onboarding/probe-ollama')) {
        return Promise.resolve({ ok: false, status: 200, json: async () => ({}) });
      }
      if (String(url).includes('/api/ai/providers')) {
        return Promise.reject(new Error('offline'));
      }
      return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
    });

    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));

    const select = await screen.findByRole('combobox', { name: /^provider$/i });
    expect(screen.getByLabelText(/^api key$/i)).toBeInTheDocument();
    expect(
      Array.from(select.querySelectorAll('option')).map((o) => o.value)
    ).toEqual(expect.arrayContaining(['openai', 'openrouter', 'anthropic', 'deepseek', 'glm']));

    const fetchMock = global.fetch as jest.Mock;
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.filter(([url]) =>
          String(url).includes('/api/ai/providers')
        )
      ).toHaveLength(1);
    });
    expect(
      screen.queryByTestId('onboarding-configured-model')
    ).not.toBeInTheDocument();

    fireEvent.change(select, { target: { value: 'deepseek' } });
    expect(
      screen.queryByTestId('onboarding-configured-model')
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(/check availability after saving/i)
    ).not.toBeInTheDocument();
    expect(screen.getByText(/usage may incur provider costs/i)).toBeInTheDocument();
    expect(fetchMock.mock.calls).toHaveLength(2);
  });

  const goToReadyWithoutProvider = () => {
    renderWizard();
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Set up without a model/i }));
  };

  it('creates the browser sample only after the explicit action', async () => {
    mockCreateBrowserSample.mockResolvedValue('run-123');
    goToReadyWithoutProvider();

    expect(screen.getByText(/fictional five-row CSV and assignment/i)).toBeInTheDocument();
    expect(screen.getByText(/no model or send is needed/i)).toBeInTheDocument();
    expect(screen.getByText(/USD 232,990\.00/i)).toBeInTheDocument();
    expect(screen.getByText(/employee training/i)).toBeInTheDocument();
    expect(mockCreateBrowserSample).not.toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole('button', { name: /Create sample document/i })
    );

    expect(
      await screen.findByRole('button', { name: /Open sample assignment/i })
    ).toBeInTheDocument();
    expect(mockCreateBrowserSample).toHaveBeenCalledTimes(1);
    expect(mockCreateBrowserSample).toHaveBeenCalledWith();
  });

  it('locks duplicate create clicks and Back/finish while the sample is pending', async () => {
    let resolveCreate: ((value: string) => void) | undefined;
    const pending = new Promise<string>((resolve) => {
      resolveCreate = resolve;
    });
    mockCreateBrowserSample.mockReturnValue(pending);
    goToReadyWithoutProvider();

    const create = screen.getByRole('button', {
      name: /Create sample document/i,
    });
    fireEvent.click(create);
    fireEvent.click(create);

    expect(mockCreateBrowserSample).toHaveBeenCalledTimes(1);
    expect(
      screen.getByRole('button', { name: /Creating sample/i })
    ).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Back$/i })).toBeDisabled();
    expect(
      screen.getByRole('button', { name: 'Start Automating' })
    ).toBeDisabled();

    resolveCreate?.('run-123');

    expect(
      await screen.findByRole('button', { name: /Open sample assignment/i })
    ).toBeInTheDocument();
  });

  it('offers a generic retry without exposing the raw sample error', async () => {
    mockCreateBrowserSample
      .mockRejectedValueOnce(new Error('RAW BACKEND DETAIL'))
      .mockResolvedValueOnce('run-123');
    goToReadyWithoutProvider();

    fireEvent.click(
      screen.getByRole('button', { name: /Create sample document/i })
    );

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/Check Assignments first/i);
    expect(alert).not.toHaveTextContent(/RAW BACKEND DETAIL/);

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));

    expect(
      await screen.findByRole('button', { name: /Open sample assignment/i })
    ).toBeInTheDocument();
    expect(mockCreateBrowserSample).toHaveBeenCalledTimes(2);
  });

  it('completes onboarding before routing to the created assignment', async () => {
    mockCreateBrowserSample.mockResolvedValue('run/abc 123');
    mockFetch([
      { match: '/api/onboarding/update', res: () => ({ ok: true, json: {} }) },
    ]);
    goToReadyWithoutProvider();

    fireEvent.click(
      screen.getByRole('button', { name: /Create sample document/i })
    );
    fireEvent.click(
      await screen.findByRole('button', { name: /Open sample assignment/i })
    );

    await waitFor(() => {
      expect(mockPush).toHaveBeenCalledWith(
        '/assignments?run=run%2Fabc%20123'
      );
    });
    await waitFor(() => {
      expect(mockOnClose).toHaveBeenCalled();
    });
    expect(mockOnUpdate).toHaveBeenCalledWith({ onboarding_completed: true });

    const post = (global.fetch as jest.Mock).mock.calls.find(
      ([url]: [string, RequestInit?]) =>
        String(url).includes('/api/onboarding/update')
    );
    expect(JSON.parse(post[1].body)).toEqual({
      completed: true,
      step: 'completed',
    });
  });

  it('does not route when the onboarding update fails', async () => {
    mockCreateBrowserSample.mockResolvedValue('run-123');
    mockFetch([
      {
        match: '/api/onboarding/update',
        res: () => ({ ok: false, status: 500, json: {} }),
      },
    ]);
    goToReadyWithoutProvider();

    fireEvent.click(
      screen.getByRole('button', { name: /Create sample document/i })
    );
    fireEvent.click(
      await screen.findByRole('button', { name: /Open sample assignment/i })
    );

    await waitFor(() => {
      expect(mockToast.toast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Could not complete onboarding',
          variant: 'destructive',
        })
      );
    });
    expect(mockPush).not.toHaveBeenCalled();
    expect(mockOnClose).not.toHaveBeenCalled();
  });

  it('ignores a sample result that resolves after the wizard closes', async () => {
    let resolveCreate: ((value: string) => void) | undefined;
    const pending = new Promise<string>((resolve) => {
      resolveCreate = resolve;
    });
    mockCreateBrowserSample.mockReturnValue(pending);

    const props = {
      onClose: mockOnClose,
      user: { first_name: 'Ada' },
      onUpdate: mockOnUpdate,
    };
    const { rerender } = render(<OnboardingWizard isOpen {...props} />);
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Next/i }));
    fireEvent.click(screen.getByRole('button', { name: /Set up without a model/i }));
    fireEvent.click(
      screen.getByRole('button', { name: /Create sample document/i })
    );

    rerender(<OnboardingWizard isOpen={false} {...props} />);
    await act(async () => {
      resolveCreate?.('run-123');
    });

    expect(
      screen.queryByRole('button', { name: /Open sample assignment/i })
    ).not.toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
  });
});
