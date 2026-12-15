import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, nextTick, ref } from 'vue'
import PrimeVue from 'primevue/config'
import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import MultiSelect from 'primevue/multiselect'
import { FilterMatchMode } from '@primevue/core/api'

const flushTransitions = async () => {
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 30))
  await nextTick()
}

describe('Dashboard DataTable column filter menu', () => {
  let wrapper: VueWrapper | null = null

  beforeEach(() => {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    })
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    document.body.innerHTML = ''
  })

  it('keeps the filter menu open when selecting a MultiSelect option and applies the filter', async () => {
    const TestTable = defineComponent({
      components: { DataTable, Column, MultiSelect },
      setup() {
        const filters = ref({
          location: { value: null as number[] | null, matchMode: FilterMatchMode.IN },
        })
        const locations = [
          { id: 1, name: 'Zurich' },
          { id: 2, name: 'Bern' },
        ]
        const onFilter = vi.fn()
        return { filters, locations, onFilter }
      },
      template: `
        <DataTable
          lazy
          :value="[]"
          filter-display="menu"
          v-model:filters="filters"
          @filter="onFilter"
        >
          <Column field="location" header="Location" :show-filter-match-modes="false">
            <template #filter="{ filterModel }">
              <MultiSelect
                v-model="filterModel.value"
                :options="locations"
                :show-toggle-all="false"
                option-label="name"
                option-value="id"
              />
            </template>
          </Column>
        </DataTable>
      `,
    })

    wrapper = mount(TestTable, {
      attachTo: document.body,
      global: {
        plugins: [PrimeVue],
        stubs: {
          transition: false,
          Transition: false,
        },
      },
    })
    await flushTransitions()

    const filterButton = document.querySelector('button[aria-haspopup="true"]') as HTMLButtonElement
    expect(filterButton).not.toBeNull()
    filterButton.click()
    await flushTransitions()

    const filterOverlay = document.querySelector('.p-datatable-filter-overlay')
    expect(filterOverlay).not.toBeNull()

    const multiSelect = filterOverlay!.querySelector('.p-multiselect') as HTMLElement
    expect(multiSelect).not.toBeNull()
    multiSelect.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    multiSelect.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushTransitions()

    const option = document.querySelector('.p-multiselect-overlay li[role="option"]') as HTMLElement
    expect(option).not.toBeNull()
    option.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    option.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushTransitions()

    // Regression check: clicking a portal option must not close the column filter menu
    const overlayAfterSelect = document.querySelector('.p-datatable-filter-overlay')
    expect(overlayAfterSelect).not.toBeNull()

    const applyButton = overlayAfterSelect!.querySelector(
      '.p-datatable-filter-apply-button',
    ) as HTMLButtonElement
    expect(applyButton).not.toBeNull()
    applyButton.click()
    await flushTransitions()

    const vm = wrapper.vm as unknown as {
      filters: { location: { value: number[] | null } }
      onFilter: ReturnType<typeof vi.fn>
    }
    expect(vm.filters.location.value).toEqual([1])
    expect(vm.onFilter).toHaveBeenCalledTimes(1)
  })
})
