/* SPDX-License-Identifier: Apache-2.0 */
/* Private CPython adapter. Only the independent planner checker accepts a layout. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdint.h>
#include "holdfast.h"

/* Frames are little-endian and compact rows are not word aligned. */
static int store(unsigned char *dst, PyObject *value) {
    uint64_t word;
    if (PyLong_AsUInt64(value, &word) < 0) return -1;
    for (int i = 0; i < 8; ++i) dst[i] = (unsigned char)(word >> (8 * i));
    return 0;
}

static int field(unsigned char *dst, PyObject *buffer, PyObject *name) {
    PyObject *value = PyObject_GetAttr(buffer, name);
    if (!value) return -1;
    int status = store(dst, value);
    Py_DECREF(value);
    return status;
}

static int pack(unsigned char *dst, PyObject *buffer, PyObject *size, PyObject *alignment,
                PyObject *intervals) {
    if (field(dst, buffer, size) < 0 || field(dst + 8, buffer, alignment) < 0)
        return -1;
    PyObject *spans = PyObject_GetAttr(buffer, intervals);
    if (!spans) return -1;
    PyObject *span = PyTuple_Check(spans) && PyTuple_GET_SIZE(spans) == 1
        ? PyTuple_GET_ITEM(spans, 0) : NULL;
    int status = -1;
    if (!span || !PyTuple_Check(span) || PyTuple_GET_SIZE(span) != 2)
        PyErr_SetString(PyExc_ValueError, "expected one interval per buffer");
    else if (store(dst + 16, PyTuple_GET_ITEM(span, 0)) == 0)
        status = store(dst + 24, PyTuple_GET_ITEM(span, 1));
    Py_DECREF(spans);
    return status;
}

static PyObject *place(PyObject *self, PyObject *args) {
    PyObject *buffers, *limit;
    uint64_t capacity;
    if (!PyArg_ParseTuple(args, "O!O:place", &PyTuple_Type, &buffers, &limit)
        || PyLong_AsUInt64(limit, &capacity) < 0) return NULL;
    Py_ssize_t n = PyTuple_GET_SIZE(buffers);
    if (!n) return PyTuple_New(0);
    const hf_word count = (hf_word)n;
    const size_t stride = n <= 512 ? 42 : 40;
    const hf_word length = n <= 512 ? 42 * count : hf_FrameBytes(count);
    if (length > PY_SSIZE_T_MAX || length / stride < count) return PyErr_NoMemory();
    unsigned char *data = PyMem_Calloc((size_t)length, 1);
    if (!data) return PyErr_NoMemory();
    PyObject *result = NULL;
    /* Resolve each name once for the whole frame. */
    PyObject *size = PyUnicode_InternFromString("size");
    PyObject *alignment = PyUnicode_InternFromString("alignment");
    PyObject *intervals = PyUnicode_InternFromString("intervals");
    if (!size || !alignment || !intervals) goto done;
    for (Py_ssize_t i = 0; i < n; ++i) {
        if (pack(data + i * stride, PyTuple_GET_ITEM(buffers, i), size, alignment, intervals) < 0)
            goto done;
    }

    hf_word status;
    if (n <= 512) {
        status = hf_Place(data, length, count, capacity);
    } else {
        Py_BEGIN_ALLOW_THREADS
        status = hf_PlaceSparse(data, length, count, capacity);
        if (status == hf_Dense(count))
            status = hf_SweepRows(data, length, count, capacity);
        Py_END_ALLOW_THREADS
    }
    if (status < count) {
        result = Py_NewRef(Py_None);
    } else if (status != count) {
        PyErr_SetString(PyExc_ValueError, "invalid HoldFast interval frame");
    } else {
        result = PyTuple_New(n);
        if (!result) goto done;
        for (Py_ssize_t i = 0; i < n; ++i) {
            const unsigned char *src = data + i * stride + 32;
            uint64_t word = 0;
            for (int j = 0; j < 8; ++j) word |= (uint64_t)src[j] << (8 * j);
            PyObject *offset = PyLong_FromUInt64(word);
            if (!offset) {
                Py_CLEAR(result);
                goto done;
            }
            PyTuple_SET_ITEM(result, i, offset);
        }
    }
done:
    Py_XDECREF(intervals);
    Py_XDECREF(alignment);
    Py_XDECREF(size);
    PyMem_Free(data);
    return result;
}

static PyMethodDef methods[] = {
    {"place", place, METH_VARARGS, "Return offsets in input order or None if first fit exhausted capacity."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_holdfast", NULL, 0, methods
};

PyMODINIT_FUNC PyInit__holdfast(void) {
    return PyModule_Create(&module);
}
